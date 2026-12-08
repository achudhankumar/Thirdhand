"""Phase 2 Rock-Solid Core verification tests (mock-only, offline)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from database.astra_db import AstraMemory, RevisionConflict, normalize_user_id
from database.inbox import Inbox
from routers.webhook import router
from services.http import UpstreamError
from services.jobs import JobContext, current_job
from services.llm_orchestrator import LLMOrchestrator, detect_user_input_mode
from services.llm_router import (
    AIModelRejectedError,
    AITransientError,
    ProviderRouter,
    is_valid_gemini_model,
    resolve_gemini_model,
)
from services.outbound import DeliveryUncertain, Outbound


def _signed_webhook(settings, data: dict) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(data).encode()
    signature = (
        "sha256="
        + hmac.new(
            settings.meta_app_secret.get_secret_value().encode(),
            body,
            hashlib.sha256,
        ).hexdigest()
    )
    return body, {"x-hub-signature-256": signature, "content-type": "application/json"}


def _webhook_payload(message_id: str, sender: str = "919876543210", text: str = "Hello") -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "123456"},
                            "messages": [
                                {
                                    "id": message_id,
                                    "from": sender,
                                    "timestamp": str(int(time.time())),
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ]
            }
        ],
    }


@pytest.mark.asyncio
async def test_full_chain_webhook_inbox_orchestrator_outbound_and_dedup(settings, memory):
    app = FastAPI()
    app.state.settings = settings
    inbox = Inbox(settings.inbox_path, max_pending=20, rate_limit_max=10, rate_limit_window=60.0)
    await inbox.initialize()
    app.state.inbox = inbox
    app.include_router(router)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        data = _webhook_payload("wamid.phase2.1", text="Vanakkam, weather eppadi iruku?")
        body, headers = _signed_webhook(settings, data)

        # Send same signed webhook twice -> strict deduplication
        r1 = await client.post("/webhook", content=body, headers=headers)
        r2 = await client.post("/webhook", content=body, headers=headers)
        assert r1.status_code == 200 and r1.json()["status"] == "accepted"
        assert r2.status_code == 200 and r2.json()["status"] == "accepted"

    with inbox._connection() as db:
        count = db.execute("SELECT COUNT(*) FROM inbox WHERE id='wamid.phase2.1'").fetchone()[0]
        assert count == 1

    job = await inbox.claim()
    assert job is not None
    assert job["id"] == "wamid.phase2.1"

    sender = job["message"]["from"]
    text = job["message"]["text"]["body"]
    customer_time = int(job["message"]["timestamp"])

    await memory.update_profile(
        sender,
        {"language": "tanglish", "onboarding_step": "completed"},
    )
    mock_client = AsyncMock()
    mock_client.chat.completions.create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Vanakkam bro! Weather nalla iruku.", tool_calls=None))]
        )
    )
    orchestrator = LLMOrchestrator(
        settings,
        memory,
        None,
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        client=mock_client,
    )
    reply_text = await orchestrator.respond(sender, text)
    assert "Weather nalla iruku" in reply_text

    outbound = Outbound(inbox, max_retries=2, base_delay=0.0, max_delay=0.0)
    token = current_job.set(
        JobContext(
            inbox=inbox,
            job_id=job["id"],
            lease_token=job["lease_token"],
            sender=sender,
            customer_time=customer_time,
        )
    )
    try:
        attempts = 0

        async def flaky_send():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise UpstreamError("temporary 503", http_status=503)
            return {"messages": [{"id": "wamid.out.1"}]}

        res = await outbound.send(sender, {"text": reply_text}, flaky_send)
        assert res["messages"][0]["id"] == "wamid.out.1"
        assert attempts == 2
    finally:
        current_job.reset(token)

    await inbox.finish(job["id"], True, job["lease_token"])

    # Monotonic delivery status reconciliation via signed webhook (delivered -> sent must NOT regress)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        for st in ("delivered", "sent"):
            status_payload = {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "metadata": {"phone_number_id": "123456"},
                                    "statuses": [
                                        {
                                            "id": "wamid.out.1",
                                            "status": st,
                                            "timestamp": str(int(time.time())),
                                        }
                                    ],
                                },
                            }
                        ]
                    }
                ],
            }
            s_body, s_headers = _signed_webhook(settings, status_payload)
            s_resp = await client.post("/webhook", content=s_body, headers=s_headers)
            assert s_resp.status_code == 200

    with inbox._connection() as db:
        row = db.execute("SELECT state FROM outbound WHERE provider_id='wamid.out.1'").fetchone()
        assert row["state"] == "delivered"


@pytest.mark.asyncio
async def test_webhook_rate_limiting_and_outbound_delivery_uncertain(settings):
    inbox = Inbox(settings.inbox_path, max_pending=50, rate_limit_max=2, rate_limit_window=60.0)
    await inbox.initialize()

    app = FastAPI()
    app.state.settings = settings
    app.state.inbox = inbox
    app.include_router(router)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        for i in range(2):
            body, headers = _signed_webhook(settings, _webhook_payload(f"wamid.rl.{i}", sender="919999999999"))
            resp = await client.post("/webhook", content=body, headers=headers)
            assert resp.status_code == 200
            assert resp.json()["status"] == "accepted"

        body3, headers3 = _signed_webhook(settings, _webhook_payload("wamid.rl.2", sender="919999999999"))
        resp3 = await client.post("/webhook", content=body3, headers=headers3)
        assert resp3.status_code == 429
        assert resp3.json()["status"] == "rate_limited"

    # Ambiguous ReadTimeout must NEVER retry and must raise DeliveryUncertain
    job = await inbox.claim()
    sender = job["message"]["from"]
    outbound = Outbound(inbox, max_retries=3, base_delay=0.0, max_delay=0.0)
    token = current_job.set(
        JobContext(
            inbox=inbox,
            job_id=job["id"],
            lease_token=job["lease_token"],
            sender=sender,
            customer_time=int(job["message"]["timestamp"]),
        )
    )
    try:
        calls = 0

        async def read_timeout_send():
            nonlocal calls
            calls += 1
            raise httpx.ReadTimeout("read timed out after request sent")

        with pytest.raises(DeliveryUncertain):
            await outbound.send(sender, {"text": "hi"}, read_timeout_send)
        assert calls == 1
    finally:
        current_job.reset(token)


@pytest.mark.asyncio
async def test_per_user_memory_isolation_restart_persistence_and_cas(settings, tmp_path):
    assert normalize_user_id("whatsapp:+919876543210") == "919876543210"

    cfg = settings.model_copy(
        update={
            "environment": "development",
            "use_local_memory_fallback": True,
            "local_memory_path": str(tmp_path / "memory.json"),
        }
    )
    mem1 = AstraMemory(cfg)
    await mem1.initialize()

    await mem1.set_language("911111111111", "tamil")
    await mem1.set_language("922222222222", "english")
    await mem1.append_message("911111111111", "user", "வணக்கம்")
    await mem1.append_message("922222222222", "user", "Hello there")

    # Simulate process restart with a brand new AstraMemory instance
    mem2 = AstraMemory(cfg)
    await mem2.initialize()

    assert await mem2.get_language("whatsapp:+911111111111") == "tamil"
    assert await mem2.get_language("922222222222") == "english"

    hist_a = await mem2.get_history("911111111111", limit=10)
    hist_b = await mem2.get_history("922222222222", limit=10)
    assert [m["content"] for m in hist_a] == ["வணக்கம்"]
    assert [m["content"] for m in hist_b] == ["Hello there"]

    # RevisionConflict CAS protection
    s_a = await mem2.get_session("911111111111")
    orig_replace = mem2._collection.replace_one

    async def always_conflict(query, document):
        return SimpleNamespace(matched_count=0)

    mem2._collection.replace_one = always_conflict
    try:
        with pytest.raises(RevisionConflict):
            await mem2.update_profile("911111111111", {"city": "ConflictTest"})
    finally:
        mem2._collection.replace_one = orig_replace

    # Verify real CAS via update_profile still works and advances revision
    updated = await mem2.update_profile("911111111111", {"city": "Trichy"})
    assert updated.revision == s_a.revision + 1


@pytest.mark.asyncio
async def test_language_detection_multiturn_context_and_ai_down_failure_messages(settings, memory):
    ta = detect_user_input_mode("வணக்கம், இன்று வானிலை எப்படி இருக்கு?", "english")
    assert ta["script_mode"] == "tamil_native"

    tg = detect_user_input_mode("machan weather eppadi iruku sollu", "english")
    assert tg["script_mode"] == "tanglish"

    en = detect_user_input_mode("What is the weather today?", "english")
    assert en["script_mode"] == "english"

    # Multi-turn context passing + language persistence
    captured_messages = []

    async def fake_create(**kwargs):
        captured_messages.append(kwargs["messages"])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Here is your answer.", tool_calls=None))]
        )

    mock_client = AsyncMock()
    mock_client.chat.completions.create = AsyncMock(side_effect=fake_create)

    orchestrator = LLMOrchestrator(
        settings,
        memory,
        None,
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        client=mock_client,
    )
    uid = "919000011111"
    await memory.update_profile(uid, {"language": "english", "onboarding_step": "completed"})
    await memory.append_message(uid, "user", "My name is Karthik")
    await memory.append_message(uid, "assistant", "Nice to meet you, Karthik!")

    await orchestrator.respond(uid, "machan sollu")
    assert any(m["content"] == "My name is Karthik" for m in captured_messages[0])
    assert (await memory.get_session(uid)).profile["language"] == "tanglish"

    # When AI provider is down / rate-limited, raise UpstreamError on respond() and return honest failure on handle_interactive_turn()
    mock_client.chat.completions.create = AsyncMock(
        side_effect=UpstreamError("429 Too Many Requests", http_status=429)
    )
    with pytest.raises(UpstreamError):
        await orchestrator.respond(uid, "tell me a joke")

    wa_fail = await orchestrator.handle_interactive_turn(uid, "வணக்கம் உதவவும்")
    assert wa_fail["status"] == "failed"
    assert wa_fail["evidence"] is None
    assert "AI" in wa_fail["reply"]


@pytest.mark.asyncio
async def test_gemini_model_validation_fallback_and_retry_backoff(settings):
    assert is_valid_gemini_model("gemini-2.5-flash") is True
    assert is_valid_gemini_model("invalid-model-xyz") is False
    assert resolve_gemini_model("invalid-model-xyz") == "gemini-3.5-flash-lite"

    router_svc = ProviderRouter(settings)
    seen_models: list[str] = []
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    attempts = 0

    async def gemini_call(model_name: str) -> str:
        nonlocal attempts
        seen_models.append(model_name)
        if model_name == "gemini-2.5-flash":
            raise AIModelRejectedError("404 model not found", status_code=404)
        attempts += 1
        if attempts == 1:
            raise AITransientError("429 rate limited", status_code=429)
        return "Verified Gemini fallback response"

    res = await router_svc.call_with_fallback(
        gemini_call=gemini_call,
        configured_gemini_model="gemini-2.5-flash",
        max_retries=2,
        base_delay=0.1,
        sleep_fn=fake_sleep,
    )
    assert res["status"] == "success"
    assert res["model"] == "gemini-3.5-flash-lite"
    assert seen_models[0] == "gemini-2.5-flash"
    assert "gemini-3.5-flash-lite" in seen_models
    assert sleeps == [0.1]

    # All providers down -> honest failed result, never fake a reply
    async def always_down(_model: str) -> str:
        raise AITransientError("503 service unavailable", status_code=503)

    failed = await router_svc.call_with_fallback(
        gemini_call=always_down,
        openai_call=None,
        max_retries=1,
        base_delay=0.05,
        sleep_fn=fake_sleep,
    )
    assert failed["status"] == "failed"
    assert failed["success"] is False
    assert failed["evidence"] is None
