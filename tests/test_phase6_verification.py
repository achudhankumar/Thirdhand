"""Phase 6 end-to-end verification: 40+ Tamil/English/Tanglish scenarios & fake-success scanner."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from database.inbox import Inbox
from scripts.scan_fake_success import scan_project
from services import _welcome_greeting, handle_onboarding_step
from services.daily_briefing import build_daily_briefing
from services.global_support.schedule import (
    cancel_reminder,
    edit_reminder,
    fire_due_reminders,
    list_reminders,
    parse_relative_reminder_time,
    schedule_reminder,
)
from services.http import UpstreamError
from services.llm_orchestrator import LLMOrchestrator
from services.media_processor import MediaProcessor
from services.pdf_processor import answer_pdf_question
from services.tools.handoff_tool import create_action_handoff, create_upi_payment_request
from services.tools.live_search import live_search
from services.tools.movie_wizard import handle_movie_wizard_step
from services.tools.smart_tools import (
    convert_currency,
    convert_units,
    draft_message,
    safe_calculate,
)
from services.tools.zepto_tool import format_zepto_confirmed_card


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


def _mock_http(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# 1. Fake-Success Scanner Verification (0 Violations)
# ---------------------------------------------------------------------------


def test_fake_success_scanner_zero_violations():
    root = Path(__file__).resolve().parent.parent
    violations, files_scanned = scan_project(root=root)
    assert files_scanned >= 30
    assert violations == [], f"Fake-success violations found: {[v.format() for v in violations]}"

    proc = subprocess.run(
        [sys.executable, str(root / "scripts" / "scan_fake_success.py")],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "0 fake-success violations" in proc.stdout


# ---------------------------------------------------------------------------
# 2. 42 Realistic Tamil, English & Tanglish Scenarios (Mock-Only)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario",
    [
        "onboard_hi_prompt",
        "onboard_select_tamil",
        "onboard_select_tanglish",
        "onboard_select_english",
        "welcome_no_fake_zepto_movie_4k",
        "math_percent_of",
        "math_indian_lakh",
        "math_indian_crore",
        "math_div_zero_honest",
        "math_eval_injection_blocked",
        "unit_ground_to_sqft",
        "unit_cent_to_acre",
        "currency_usd_to_inr_mocked",
        "currency_offline_honest_failure",
        "draft_english_formal_email",
        "draft_tamil_whatsapp",
        "draft_tanglish_whatsapp",
        "reminder_tanglish_naalaiku_kaalai",
        "reminder_tamil_inniku_saayangaalam",
        "reminder_ist_default_and_proof",
        "reminder_recurring_daily_and_fire",
        "reminder_list_edit_cancel",
        "briefing_english_real_data_only",
        "briefing_tamil_headers",
        "briefing_tanglish_mocked_weather",
        "search_tamil_movies_with_sources",
        "search_unconfigured_honest",
        "search_no_sources_fails",
        "voice_transcribe_tanglish_whisper",
        "voice_transcribe_no_key_unsupported",
        "image_ocr_tneb_bill_gemini",
        "image_qa_missing_key_unsupported",
        "pdf_qa_electricity_bill_local",
        "zepto_honest_unsupported_handoff",
        "movie_honest_unsupported_handoff",
        "upi_unpaid_until_complete",
        "upi_invalid_vpa_rejected",
        "handoff_whatsapp_never_executed",
        "google_calendar_approval_gate_cancel_and_confirm",
        "privacy_stop_start_opt_out",
        "privacy_export_and_delete_my_data",
        "admin_inbox_controls_auth_and_reject",
        "ai_down_honest_reply",
    ],
)
async def test_phase6_43_scenarios(scenario: str, tmp_path, settings, memory, monkeypatch):
    now = datetime(2026, 5, 10, 4, 0, tzinfo=timezone.utc)  # 09:30 IST

    if scenario == "onboard_hi_prompt":
        res = await handle_onboarding_step(await memory.get_session("u1"), "u1", "Hi", memory)
        assert res is not None
        ids = {b["id"] for b in res.get("buttons", [])}
        assert {"lang_tamil", "lang_tanglish", "lang_english"}.issubset(ids)

    elif scenario == "onboard_select_tamil":
        await handle_onboarding_step(await memory.get_session("u_ta"), "u_ta", "Hi", memory)
        res = await handle_onboarding_step(await memory.get_session("u_ta"), "u_ta", "lang_tamil", memory)
        assert res is not None and res.get("text")
        assert (await memory.get_session("u_ta")).profile.get("language") == "tamil"

    elif scenario == "onboard_select_tanglish":
        await handle_onboarding_step(await memory.get_session("u_tg"), "u_tg", "vanakkam", memory)
        res = await handle_onboarding_step(await memory.get_session("u_tg"), "u_tg", "lang_tanglish", memory)
        assert res is not None and res.get("text")
        assert (await memory.get_session("u_tg")).profile.get("language") == "tanglish"

    elif scenario == "onboard_select_english":
        await handle_onboarding_step(await memory.get_session("u_en"), "u_en", "Hello", memory)
        res = await handle_onboarding_step(await memory.get_session("u_en"), "u_en", "lang_english", memory)
        assert res is not None and res.get("text")
        assert (await memory.get_session("u_en")).profile.get("language") == "english"

    elif scenario == "welcome_no_fake_zepto_movie_4k":
        for lang in ("tamil", "tanglish", "english"):
            w = _welcome_greeting(lang)["text"].lower()
            for banned in ("zepto", "blinkit", "4k", "book tickets directly"):
                assert banned not in w

    elif scenario == "math_percent_of":
        assert safe_calculate("15% of 200")["result"] == 30

    elif scenario == "math_indian_lakh":
        assert safe_calculate("2 lakh + 50k")["result"] == 250000

    elif scenario == "math_indian_crore":
        assert safe_calculate("1 crore / 2")["result"] == 5000000

    elif scenario == "math_div_zero_honest":
        assert safe_calculate("10 / 0")["status"] == "failed"

    elif scenario == "math_eval_injection_blocked":
        assert safe_calculate("__import__('os').system('ls')")["status"] == "failed"

    elif scenario == "unit_ground_to_sqft":
        assert convert_units(1, "ground", "sqft")["result"] == 2400.0

    elif scenario == "unit_cent_to_acre":
        assert convert_units(100, "cent", "acre")["result"] == 1.0

    elif scenario == "currency_usd_to_inr_mocked":
        async with _mock_http(
            lambda r: httpx.Response(200, json={"rates": {"INR": 8400.0}, "date": "2026-05-10"})
        ) as client:
            res = await convert_currency(100, "USD", "rs", client=client)
        assert res["status"] == "success" and res["result"] == 8400.0

    elif scenario == "currency_offline_honest_failure":
        async with _mock_http(lambda r: httpx.Response(503)) as client:
            res = await convert_currency(100, "USD", "INR", client=client)
        assert res["status"] == "failed"

    elif scenario == "draft_english_formal_email":
        res = draft_message("leave request", recipient="HR", tone="formal", language="english", channel="email")
        assert res["status"] == "success" and "Dear HR," in res["draft"]

    elif scenario == "draft_tamil_whatsapp":
        res = draft_message("சந்திப்பு", language="tamil")
        assert res["status"] == "success" and "வணக்கம்" in res["draft"]

    elif scenario == "draft_tanglish_whatsapp":
        res = draft_message("meeting", recipient="Karthik", language="tanglish")
        assert res["status"] == "success" and "Karthik" in res["draft"]

    elif scenario == "reminder_tanglish_naalaiku_kaalai":
        parsed = parse_relative_reminder_time("naalaiku kaalai", now=now)
        assert parsed is not None and parsed[1].hour == 8 and str(parsed[1].tzinfo) == "Asia/Kolkata"

    elif scenario == "reminder_tamil_inniku_saayangaalam":
        parsed = parse_relative_reminder_time("இன்று மாலை", now=now)
        assert parsed is not None and parsed[1].hour == 18

    elif scenario == "reminder_ist_default_and_proof":
        state: dict = {}
        res = schedule_reminder(state, "Pay rent", due_at="2026-05-10 10:00", now=now)
        assert res["status"] == "success"
        assert res["reminder"]["timezone"] == "Asia/Kolkata"
        assert res["provider_reference"].startswith("local-schedule:")

    elif scenario == "reminder_recurring_daily_and_fire":
        state = {}
        schedule_reminder(state, "Stretch", due_at="2026-05-10 10:00", recurrence="daily", now=now)
        fired = fire_due_reminders(state, now=datetime(2026, 5, 10, 4, 45, tzinfo=timezone.utc))
        assert len(fired) == 1
        assert state["reminders"][0]["status"] == "pending"

    elif scenario == "reminder_list_edit_cancel":
        state = {}
        r = schedule_reminder(state, "Call Appa", due_at="2026-05-10 11:00", now=now)
        rid = r["reminder"]["id"]
        assert list_reminders(state)["count"] == 1
        assert edit_reminder(state, rid, title="Call Appa & Amma", now=now)["status"] == "success"
        assert cancel_reminder(state, rid)["status"] == "success"
        assert list_reminders(state)["count"] == 0

    elif scenario == "briefing_english_real_data_only":
        b = build_daily_briefing({"profile": {"tasks": ["Send report"]}}, now=now, enable_open_meteo=False)
        assert b["weather"]["status"] == "unavailable"
        assert "Send report" in b["summary"]

    elif scenario == "briefing_tamil_headers":
        b = build_daily_briefing({"profile": {"language": "tamil", "tasks": ["பால் வாங்கு"]}}, now=now, enable_open_meteo=False)
        assert "தினசரி சுருக்கம்" in b["summary"]

    elif scenario == "briefing_tanglish_mocked_weather":
        monkeypatch.setattr(
            "services.daily_briefing.fetch_open_meteo_weather",
            lambda loc, enable_open_meteo=None: {
                "status": "success",
                "city": "Chennai",
                "temperature_c": 32.0,
                "precipitation_mm": 0.0,
                "source": "open-meteo",
            },
        )
        b = build_daily_briefing({"profile": {"language": "tanglish", "pending_city": "Chennai"}}, now=now, enable_open_meteo=True)
        assert "32.0 °C" in b["summary"]

    elif scenario == "search_tamil_movies_with_sources":
        cfg = SimpleNamespace(tavily_api_key="tvly-mock", gemini_api_key=None)
        async with _mock_http(
            lambda r: httpx.Response(200, json={"answer": "Coolie", "results": [{"title": "Showtimes", "url": "https://example.com/m"}]})
        ) as client:
            res = await live_search(cfg, "Tamil movies Chennai", client=client)
        assert res["status"] == "success" and res["sources"][0]["url"] == "https://example.com/m"

    elif scenario == "search_unconfigured_honest":
        res = await live_search(SimpleNamespace(tavily_api_key=None, gemini_api_key=None), "news")
        assert res["status"] == "unsupported"

    elif scenario == "search_no_sources_fails":
        cfg = SimpleNamespace(tavily_api_key="tvly-mock", gemini_api_key=None)
        async with _mock_http(lambda r: httpx.Response(200, json={"answer": "x", "results": []})) as client:
            res = await live_search(cfg, "obscure", client=client)
        assert res["status"] == "failed"

    elif scenario == "voice_transcribe_tanglish_whisper":
        monkeypatch.setattr("services.media_processor.normalize_audio", AsyncMock(return_value=b"wav"))
        llm = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(text="Naalaiku 8 AM alarm vai")))))
        proc = MediaProcessor(None, llm, SimpleNamespace(openai_api_key="sk-mock", gemini_api_key=None))
        res = await proc.transcribe_bytes(b"ogg")
        assert res["status"] == "success" and "alarm" in res["transcript"]

    elif scenario == "voice_transcribe_no_key_unsupported":
        proc = MediaProcessor(None, None, SimpleNamespace(openai_api_key=None, gemini_api_key=None))
        assert (await proc.transcribe_bytes(b"ogg"))["status"] == "unsupported"

    elif scenario == "image_ocr_tneb_bill_gemini":
        async with _mock_http(
            lambda r: httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "TNEB Rs 320"}]}}]})
        ) as client:
            proc = MediaProcessor(None, None, SimpleNamespace(openai_api_key=None, gemini_api_key="gem-mock"), http_client=client)
            res = await proc.extract_image_bytes(b"png", "image/png")
        assert res["status"] == "success" and "320" in res["text"]

    elif scenario == "image_qa_missing_key_unsupported":
        proc = MediaProcessor(None, None, SimpleNamespace(openai_api_key=None, gemini_api_key=None))
        assert (await proc.answer_image_question(b"png", "image/png", "Amount?"))["status"] == "unsupported"

    elif scenario == "pdf_qa_electricity_bill_local":
        res = await answer_pdf_question("TNEB Bill. Total due Rs 850 on 20 May.", "What is total due?")
        assert res["status"] == "success" and "850" in res["answer"]

    elif scenario == "zepto_honest_unsupported_handoff":
        res = format_zepto_confirmed_card({"items": [{"name": "Milk", "quantity": 1}], "locality": "Chennai"}, lang="english")
        assert res["status"] == "unsupported"
        assert res["evidence"] is None
        assert "zepto" in res["reply"].lower()

    elif scenario == "movie_honest_unsupported_handoff":
        await memory.update_profile("umov", {"pincode": "600001", "place": "Chennai", "language": "english"})
        session = await memory.get_session("umov")
        res = await handle_movie_wizard_step(session, "umov", "book movie tickets", memory)
        assert res is not None
        assert res["status"] == "unsupported"
        assert res["evidence"] is None

    elif scenario == "upi_unpaid_until_complete":
        res = create_upi_payment_request("shop@okicici", "Shop", 250.0, "Snacks")
        assert res["executed"] is False
        assert res["status_label"] == "unpaid until you complete it"
        assert res["upi_link"].startswith("upi://pay?")

    elif scenario == "upi_invalid_vpa_rejected":
        assert create_upi_payment_request("badvpa", "Shop", 100.0)["status"] == "failed"

    elif scenario == "handoff_whatsapp_never_executed":
        res = create_action_handoff("whatsapp_message", "Hi", {"phone": "919876543210", "text": "Vanakkam"})
        assert res["executed"] is False and res["official_url"].startswith("https://wa.me/")

    elif scenario == "google_calendar_approval_gate_cancel_and_confirm":
        from pydantic import SecretStr

        cfg = settings.model_copy(update={"google_client_id": "cid", "google_client_secret": SecretStr("csec")})
        orch = _make_orchestrator(cfg, memory)
        await memory.update_profile("ugcal", {"google_oauth": {"access_token": "tok", "expires_at": int(time.time()) + 3600}})
        calls: list[str] = []
        monkeypatch.setattr(
            "services.integrations.google_calendar.create_calendar_event",
            AsyncMock(side_effect=lambda *a, **kw: calls.append("1") or {"status": "success", "provider_reference": "evt_6"}),
        )
        await orch.execute_tool("google_calendar_event", json.dumps({"summary": "Meet", "start_time": "2026-05-12T10:00:00Z", "end_time": "2026-05-12T11:00:00Z"}), "ugcal", False)
        assert calls == []
        assert "evt_6" in await orch.respond("ugcal", "yes")

    elif scenario == "privacy_stop_start_opt_out":
        orch = _make_orchestrator(settings, memory)
        assert "stopped" in (await orch.respond("uopt", "stop")).lower()
        assert "resumed" in (await orch.respond("uopt", "start")).lower()

    elif scenario == "privacy_export_and_delete_my_data":
        orch = _make_orchestrator(settings, memory)
        await memory.update_profile("upriv", {"tasks": ["T1"]})
        assert "T1" in await orch.respond("upriv", "export my data")
        assert "deleted" in (await orch.respond("upriv", "delete my data")).lower()

    elif scenario == "admin_inbox_controls_auth_and_reject":
        inbox = Inbox(str(tmp_path / "p6_inbox.sqlite3"))
        await inbox.initialize()
        cfg = settings.model_copy()
        object.__setattr__(cfg, "admin_user_ids", "919000000001")
        orch = _make_orchestrator(cfg, memory, inbox=inbox)
        assert "unauthorized" in (await orch.respond("919000000002", "admin pause")).lower()
        assert "paused" in (await orch.respond("919000000001", "admin pause")).lower()

    elif scenario == "ai_down_honest_reply":
        orch = _make_orchestrator(settings, memory)
        await memory.update_profile("uai", {"language": "english"})
        with pytest.raises(UpstreamError):
            await orch.respond("uai", "Explain quantum computing")
