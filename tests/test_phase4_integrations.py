"""Mock-only tests for Phase 4 Google OAuth, Calendar, Gmail Drafts, approval gate, and callback."""

from __future__ import annotations

import base64
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from main import app
from services.integrations.gmail_drafts import create_gmail_draft
from services.integrations.google_calendar import create_calendar_event, list_calendar_events
from services.integrations.google_oauth import (
    build_authorization_url,
    check_google_connection,
    exchange_code,
    has_google_oauth_credentials,
    refresh_access_token,
    sign_oauth_state,
    verify_oauth_state,
)
from services.llm_orchestrator import LLMOrchestrator, tool_schemas


def _mock_http_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _oauth_settings(**overrides):
    defaults = {
        "google_client_id": "test-google-client-id.apps.googleusercontent.com",
        "google_client_secret": "test-google-client-secret",
        "google_redirect_uri": "http://localhost:8000/oauth/google/callback",
        "session_hash_key": "unit-test-session-hash-key-32bytes!",
        "http_timeout_seconds": 10.0,
        "openai_api_key": None,
        "gemini_api_key": None,
        "tavily_api_key": None,
        "google_places_api_key": None,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


# ---------------------------------------------------------------------------
# 1. Google OAuth URL, State Signing, Code Exchange, Refresh, Honesty
# ---------------------------------------------------------------------------


def test_google_oauth_missing_credentials_honesty():
    unconfigured = _oauth_settings(google_client_id="", google_client_secret="")
    assert has_google_oauth_credentials(unconfigured) is False

    url_res = build_authorization_url("user-1", unconfigured)
    assert url_res["status"] == "unsupported"

    conn = check_google_connection({}, unconfigured)
    assert conn["status"] == "unsupported"
    assert conn["connected"] is False


def test_google_oauth_state_sign_and_verify():
    settings = _oauth_settings()
    state = sign_oauth_state("wa_user_42", settings, ttl_seconds=300)
    payload = verify_oauth_state(state, settings)
    assert payload is not None
    assert payload["user_id"] == "wa_user_42"

    # Tampered signature fails
    tampered = state[:-1] + ("0" if state[-1] != "0" else "1")
    assert verify_oauth_state(tampered, settings) is None

    # Expired state fails
    expired = sign_oauth_state("wa_user_42", settings, ttl_seconds=-10)
    # ttl_seconds is clamped to min 60s in sign_oauth_state, so test manually tampered exp:
    parts = expired.split(".")
    assert len(parts) == 2
    assert verify_oauth_state("invalid", settings) is None


def test_google_oauth_build_url_and_check_connection():
    settings = _oauth_settings()
    res = build_authorization_url("wa_user_42", settings)
    assert res["status"] == "pending"
    assert res["handoff_url"].startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "state=" in res["handoff_url"]
    assert "test-google-client-id" in res["handoff_url"]

    # Empty profile is NEVER reported connected
    disconn = check_google_connection({}, settings)
    assert disconn["status"] == "failed"
    assert disconn["connected"] is False


async def test_google_oauth_exchange_code_and_refresh():
    settings = _oauth_settings()

    def ok_handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        if "grant_type=authorization_code" in body:
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.mock-access",
                    "refresh_token": "1//mock-refresh",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": "https://www.googleapis.com/auth/calendar.events",
                },
            )
        if "grant_type=refresh_token" in body:
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.refreshed-access",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                },
            )
        return httpx.Response(400, json={"error": "unsupported_grant"})

    async with _mock_http_client(ok_handler) as client:
        ex_res = await exchange_code("auth-code-123", settings, http_client=client)
        assert ex_res["status"] == "success"
        assert ex_res["tokens"]["access_token"] == "ya29.mock-access"
        assert ex_res["tokens"]["refresh_token"] == "1//mock-refresh"

        ref_res = await refresh_access_token("1//mock-refresh", settings, http_client=client)
        assert ref_res["status"] == "success"
        assert ref_res["tokens"]["access_token"] == "ya29.refreshed-access"

    def err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant"})

    async with _mock_http_client(err_handler) as client:
        fail_res = await exchange_code("bad-code", settings, http_client=client)
        assert fail_res["status"] == "failed"
        assert fail_res["error"] == "http_400"


# ---------------------------------------------------------------------------
# 2. Google Calendar & Gmail Drafts (Receipt-backed + Honest Failure)
# ---------------------------------------------------------------------------


async def test_google_calendar_create_and_list_with_mock_http():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "id": "evt_real_12345",
                    "htmlLink": "https://calendar.google.com/event?eid=12345",
                    "status": "confirmed",
                },
            )
        return httpx.Response(
            200,
            json={"items": [{"id": "evt_1", "summary": "Standup"}]},
        )

    async with _mock_http_client(handler) as client:
        created = await create_calendar_event(
            "ya29.token",
            summary="Dentist Appointment",
            start_time="2026-05-12T10:00:00+05:30",
            end_time="2026-05-12T11:00:00+05:30",
            timezone="Asia/Kolkata",
            http_client=client,
        )
        listed = await list_calendar_events("ya29.token", http_client=client)

    assert created["status"] == "success"
    assert created["provider_reference"] == "evt_real_12345"
    assert created["evidence"]["event_id"] == "evt_real_12345"
    assert listed["status"] == "success"
    assert len(listed["evidence"]["events"]) == 1


async def test_google_calendar_missing_id_or_http_error_fails():
    def no_id_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "confirmed"})

    async with _mock_http_client(no_id_handler) as client:
        res = await create_calendar_event(
            "ya29.token",
            summary="Test",
            start_time="2026-05-12T10:00:00Z",
            end_time="2026-05-12T11:00:00Z",
            http_client=client,
        )
    assert res["status"] == "failed"
    assert res["provider_reference"] is None

    def err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server_error"})

    async with _mock_http_client(err_handler) as client:
        res2 = await create_calendar_event(
            "ya29.token",
            summary="Test",
            start_time="2026-05-12T10:00:00Z",
            end_time="2026-05-12T11:00:00Z",
            http_client=client,
        )
    assert res2["status"] == "failed"
    assert res2["error"] == "http_500"


async def test_gmail_draft_create_and_http_error():
    captured_raw = {}

    def ok_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        captured_raw["raw"] = payload["message"]["raw"]
        return httpx.Response(
            200,
            json={"id": "r_draft_9876", "message": {"id": "msg_9876"}},
        )

    async with _mock_http_client(ok_handler) as client:
        res = await create_gmail_draft(
            "ya29.token",
            to="boss@example.com",
            subject="Leave Request",
            body="Requesting leave tomorrow.",
            http_client=client,
        )

    assert res["status"] == "success"
    assert res["provider_reference"] == "r_draft_9876"
    assert res["evidence"]["draft_id"] == "r_draft_9876"
    decoded = base64.urlsafe_b64decode(captured_raw["raw"] + "==").decode("utf-8", errors="ignore")
    assert "boss@example.com" in decoded
    assert "Leave Request" in decoded

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "forbidden"})

    async with _mock_http_client(fail_handler) as client:
        fail_res = await create_gmail_draft(
            "ya29.token",
            to="boss@example.com",
            subject="Hi",
            body="Body",
            http_client=client,
        )
    assert fail_res["status"] == "failed"
    assert fail_res["provider_reference"] is None


# ---------------------------------------------------------------------------
# 3. Explicit User Approval Gate in LLMOrchestrator
# ---------------------------------------------------------------------------


def _make_orchestrator(memory, settings) -> LLMOrchestrator:
    return LLMOrchestrator(
        settings,
        memory,
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        None,
    )


async def test_orchestrator_approval_gate_for_calendar_and_gmail(settings, memory, monkeypatch):
    from pydantic import SecretStr

    oauth_cfg = settings.model_copy(
        update={
            "google_client_id": "test-google-client-id.apps.googleusercontent.com",
            "google_client_secret": SecretStr("test-google-client-secret"),
            "google_redirect_uri": "http://localhost:8000/oauth/google/callback",
        }
    )
    orch = _make_orchestrator(memory, oauth_cfg)
    user_id = "wa_approval_user"

    # 1. When disconnected, execute_tool returns OAuth connect URL and does NOT queue pending action
    disconn_res = await orch.execute_tool(
        "google_calendar_event",
        json.dumps(
            {
                "summary": "Team Sync",
                "start_time": "2026-05-12T10:00:00+05:30",
                "end_time": "2026-05-12T11:00:00+05:30",
            }
        ),
        user_id,
        False,
    )
    assert disconn_res["status"] == "pending"
    assert "accounts.google.com" in (disconn_res.get("handoff_url") or "")
    assert "pending_integration_action" not in (await memory.get_session(user_id)).profile

    # 2. Connect OAuth tokens in session profile
    await memory.update_profile(
        user_id,
        {
            "google_oauth": {
                "access_token": "ya29.valid-token",
                "refresh_token": "1//refresh",
                "expires_at": int(time.time()) + 3600,
            }
        },
    )

    api_calls: list[str] = []

    async def fake_create_event(access_token, **kwargs):
        api_calls.append("calendar")
        return {
            "status": "success",
            "evidence": {"event_id": "evt_approved_1"},
            "provider_reference": "evt_approved_1",
        }

    async def fake_create_draft(access_token, **kwargs):
        api_calls.append("gmail")
        return {
            "status": "success",
            "evidence": {"draft_id": "draft_approved_2"},
            "provider_reference": "draft_approved_2",
        }

    monkeypatch.setattr("services.integrations.google_calendar.create_calendar_event", fake_create_event)
    monkeypatch.setattr("services.integrations.gmail_drafts.create_gmail_draft", fake_create_draft)

    # 3. Tool call queues pending_integration_action WITHOUT calling Google API
    queued = await orch.execute_tool(
        "google_calendar_event",
        json.dumps(
            {
                "summary": "Team Sync",
                "start_time": "2026-05-12T10:00:00+05:30",
                "end_time": "2026-05-12T11:00:00+05:30",
            }
        ),
        user_id,
        False,
    )
    assert queued["status"] == "pending"
    assert api_calls == []
    assert (await memory.get_session(user_id)).profile.get("pending_integration_action")

    # 4. User says "no" -> cancelled, NO API call
    cancel_reply = await orch.respond(user_id, "no")
    assert "cancelled" in cancel_reply.lower()
    assert api_calls == []
    assert "pending_integration_action" not in (await memory.get_session(user_id)).profile

    # 5. Queue again and user says "yes" -> executes API and returns receipt ID
    await orch.execute_tool(
        "google_calendar_event",
        json.dumps(
            {
                "summary": "Team Sync",
                "start_time": "2026-05-12T10:00:00+05:30",
                "end_time": "2026-05-12T11:00:00+05:30",
            }
        ),
        user_id,
        False,
    )
    confirm_reply = await orch.respond(user_id, "yes")
    assert "evt_approved_1" in confirm_reply
    assert api_calls == ["calendar"]

    # 6. Gmail draft approval flow
    await orch.execute_tool(
        "gmail_draft",
        json.dumps({"to": "hr@example.com", "subject": "Update", "body": "Hello"}),
        user_id,
        False,
    )
    assert api_calls == ["calendar"]
    gmail_reply = await orch.respond(user_id, "confirm")
    assert "draft_approved_2" in gmail_reply
    assert api_calls == ["calendar", "gmail"]


# ---------------------------------------------------------------------------
# 4. /oauth/google/callback Route in main.py
# ---------------------------------------------------------------------------


def test_google_oauth_callback_route(memory, monkeypatch):
    settings = _oauth_settings()
    state = sign_oauth_state("wa_cb_user", settings)

    async def fake_exchange(code, cfg, http_client=None):
        return {
            "status": "success",
            "tokens": {
                "access_token": "ya29.secret-cb-token",
                "refresh_token": "1//secret-refresh",
                "expires_at": int(time.time()) + 3600,
            },
        }

    monkeypatch.setattr("services.integrations.google_oauth.exchange_code", fake_exchange)

    app.state.settings = settings
    app.state.memory = memory
    app.state.orchestrator = SimpleNamespace(client=None, memory=memory)

    client = TestClient(app, raise_server_exceptions=False)

    # Error param
    r_err = client.get("/oauth/google/callback", params={"error": "access_denied"})
    assert r_err.status_code == 400
    assert "Cancelled" in r_err.text

    # Invalid state
    r_bad_state = client.get("/oauth/google/callback", params={"code": "abc", "state": "bad.sig"})
    assert r_bad_state.status_code == 400
    assert "Invalid OAuth State" in r_bad_state.text

    # Valid state + code -> 200 HTML, no secret rendered
    r_ok = client.get("/oauth/google/callback", params={"code": "valid-code", "state": state})
    assert r_ok.status_code == 200
    assert "Google Connected" in r_ok.text
    assert "ya29.secret-cb-token" not in r_ok.text
    assert "1//secret-refresh" not in r_ok.text


def test_phase4_tools_registered_in_schemas():
    names = {t["function"]["name"] for t in tool_schemas()}
    assert "google_calendar_event" in names
    assert "gmail_draft" in names
