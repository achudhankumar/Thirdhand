"""Mock-only tests for Phase 5 privacy controls, audit masking, admin ops, and health/ready."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from database.inbox import Inbox
from main import app
from services import audit_logger
from services.llm_orchestrator import LLMOrchestrator
from services.privacy import delete_user_data, export_user_data


def _make_orchestrator(settings, memory, inbox=None) -> LLMOrchestrator:
    orch = LLMOrchestrator(
        settings,
        memory,
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        None,
    )
    if inbox is not None:
        orch.global_features.inbox = inbox
    return orch


# ---------------------------------------------------------------------------
# 1. Audit Log Masking & Retention Pruning
# ---------------------------------------------------------------------------


def test_audit_log_masking_and_retention_pruning(tmp_path, monkeypatch):
    audit_file = tmp_path / "audit_log.json"
    monkeypatch.setattr(audit_logger, "AUDIT_FILE", audit_file)
    monkeypatch.setattr(audit_logger, "AUDIT_DIR", tmp_path)

    raw_phone = "919876543210"
    secret_query = "Where is my parcel 12345?"
    secret_reply = "Your parcel is in Chennai."
    secret_transcript = "Check parcel 12345 status"

    audit_logger.log_interaction(
        user_id=raw_phone,
        input_type="audio",
        user_query=secret_query,
        bot_reply=secret_reply,
        is_voice=True,
        raw_transcript=secret_transcript,
    )

    raw_text = audit_file.read_text(encoding="utf-8")
    assert raw_phone not in raw_text
    assert secret_query not in raw_text
    assert secret_reply not in raw_text
    assert secret_transcript not in raw_text
    assert "***3210" in raw_text
    assert "[REDACTED]" in raw_text

    # Add an old entry (20 days ago) and verify prune_old_logs(retention_days=14) removes it
    data = json.loads(raw_text)
    old_ts = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
    data["interactions"].append(
        {
            "id": "int_old",
            "timestamp": old_ts,
            "user_id_masked": "***9999",
            "user_hash": "oldhash",
            "input_type": "text",
            "user_query": "[REDACTED]",
            "bot_reply": "[REDACTED]",
        }
    )
    audit_file.write_text(json.dumps(data), encoding="utf-8")

    pruned = audit_logger.prune_old_logs(retention_days=14)
    assert pruned["interactions"] == 1
    assert len(json.loads(audit_file.read_text(encoding="utf-8"))["interactions"]) == 1

    # delete_user_audit_logs removes the user's remaining entry
    deleted = audit_logger.delete_user_audit_logs(raw_phone)
    assert deleted["interactions"] == 1
    assert len(json.loads(audit_file.read_text(encoding="utf-8"))["interactions"]) == 0


# ---------------------------------------------------------------------------
# 2. Export My Data, Delete My Data, and Stop/Start Opt-Out
# ---------------------------------------------------------------------------


async def test_export_delete_and_opt_out_commands(tmp_path, monkeypatch, settings, memory):
    audit_file = tmp_path / "audit_log.json"
    monkeypatch.setattr(audit_logger, "AUDIT_FILE", audit_file)
    monkeypatch.setattr(audit_logger, "AUDIT_DIR", tmp_path)

    inbox = Inbox(str(tmp_path / "inbox.sqlite3"))
    await inbox.initialize()
    user_id = "919888777666"
    other_user = "919111222333"

    await memory.update_profile(user_id, {"language": "tanglish", "tasks": ["Buy rice"]})
    await memory.append_message(user_id, "user", "Hello")
    await memory.update_profile(other_user, {"language": "english", "tasks": ["Other task"]})
    await inbox.add_reminder(user_id, 9999999999.0, "Call Amma", 100.0, "id_1")
    audit_logger.log_interaction(user_id, "text", "Hello", "Vanakkam")

    orch = _make_orchestrator(settings, memory, inbox=inbox)

    # Export my data
    export_reply = await orch.respond(user_id, "export my data")
    assert "Buy rice" in export_reply
    assert "Call Amma" in export_reply
    assert "Other task" not in export_reply

    exported = await export_user_data(user_id, memory, inbox=inbox)
    assert exported["language"] == "tanglish"
    assert exported["tasks"] == ["Buy rice"]
    assert len(exported["reminders"]) == 1

    # Stop / Start opt-out
    stop_reply = await orch.respond(user_id, "stop")
    assert "opted out" in stop_reply.lower() or "start" in stop_reply.lower()
    assert (await memory.get_session(user_id)).profile.get("opt_out") is True

    muted_reply = await orch.respond(user_id, "What is the weather?")
    assert "opted out" in muted_reply.lower() or "start" in muted_reply.lower()

    start_reply = await orch.respond(user_id, "start")
    assert "resumed" in start_reply.lower() or "welcome back" in start_reply.lower()
    assert (await memory.get_session(user_id)).profile.get("opt_out") is False

    # Delete my data
    del_reply = await orch.respond(user_id, "delete my data")
    assert "deleted" in del_reply.lower()
    assert (await memory.get_session(user_id)).profile == {}
    assert await inbox.reminders(user_id) == []
    # Other user's data remains untouched
    assert (await memory.get_session(other_user)).profile.get("tasks") == ["Other task"]


# ---------------------------------------------------------------------------
# 3. Admin Inbox Controls (Allowed for Admin, Rejected for Regular User)
# ---------------------------------------------------------------------------


async def test_admin_inbox_controls_and_inbox_pause_resume(tmp_path, settings, memory):
    inbox = Inbox(str(tmp_path / "admin_inbox.sqlite3"))
    await inbox.initialize()
    admin_id = "919000000001"
    regular_id = "919000000002"

    cfg = settings.model_copy(update={"admin_user_ids": admin_id})
    # Attach admin_user_ids even if Settings doesn't declare it as a field
    object.__setattr__(cfg, "admin_user_ids", admin_id)
    orch = _make_orchestrator(cfg, memory, inbox=inbox)

    # Regular user is rejected
    unauth = await orch.respond(regular_id, "admin inbox status")
    assert "unauthorized" in unauth.lower()
    unauth_pause = await orch.respond(regular_id, "admin pause")
    assert "unauthorized" in unauth_pause.lower()
    assert await inbox.is_paused() is False

    # Admin can pause, check status, and resume
    pause_reply = await orch.respond(admin_id, "admin pause")
    assert "paused" in pause_reply.lower()
    assert await inbox.is_paused() is True

    # While paused, claim() returns None
    await inbox.enqueue([{"id": "msg_1", "from": regular_id, "type": "text", "text": {"body": "Hello"}}])
    assert await inbox.claim() is None

    status_reply = await orch.respond(admin_id, "admin inbox status")
    assert "paused: True" in status_reply or "paused" in status_reply.lower()

    resume_reply = await orch.respond(admin_id, "admin resume")
    assert "resumed" in resume_reply.lower()
    assert await inbox.is_paused() is False
    assert (await inbox.claim()) is not None

    admin_stats = await inbox.get_admin_status()
    assert "counts" in admin_stats
    assert "919000000002" not in json.dumps(admin_stats)


# ---------------------------------------------------------------------------
# 4. /health and /ready Endpoints (Structured Status, Zero PII/Secrets)
# ---------------------------------------------------------------------------


async def test_health_and_ready_endpoints(tmp_path):
    inbox = Inbox(str(tmp_path / "health_inbox.sqlite3"))
    await inbox.initialize()
    await inbox.enqueue([{"id": "m1", "from": "919876543210", "type": "text", "text": {"body": "secret user message"}}])

    class _AliveWorker:
        def done(self) -> bool:
            return False

    app.state.inbox = inbox
    app.state.worker = _AliveWorker()

    client = TestClient(app, raise_server_exceptions=False)

    h = client.get("/health")
    assert h.status_code == 200
    h_json = h.json()
    assert h_json["status"] == "ok"
    assert h_json["live"] is True
    assert h_json["paused"] is False

    r = client.get("/ready")
    assert r.status_code == 200
    r_json = r.json()
    assert r_json["ready"] is True
    assert r_json["sqlite_ok"] is True
    assert r_json["worker_alive"] is True
    assert r_json["queue"]["pending"] == 1
    assert "919876543210" not in r.text
    assert "secret user message" not in r.text
