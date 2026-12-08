"""Mock-only tests for Phase 3 capabilities and Truth Contract guarantees."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from services.daily_briefing import build_daily_briefing
from services.global_support.schedule import (
    cancel_reminder,
    edit_reminder,
    fire_due_reminders,
    list_reminders,
    parse_relative_reminder_time,
    schedule_reminder,
)
from services.llm_orchestrator import _sanitize_whatsapp_markdown, tool_schemas
from services.media_processor import MediaProcessor
from services.pdf_processor import answer_pdf_question, summarize_pdf_text
from services.tools.handoff_tool import create_action_handoff, create_upi_payment_request
from services.tools.live_search import live_search
from services.tools.local_scout_tool import LocalScoutTool
from services.tools.smart_tools import (
    convert_currency,
    convert_units,
    draft_message,
    safe_calculate,
)


def _mock_http_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _make_settings(**overrides):
    defaults = {
        "openai_api_key": None,
        "gemini_api_key": None,
        "tavily_api_key": None,
        "google_places_api_key": None,
        "gemini_model": "gemini-2.5-flash",
        "openai_transcription_model": "whisper-1",
        "enable_open_meteo": False,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


# ---------------------------------------------------------------------------
# 1. Voice Transcription, Image OCR / Q&A, PDF Q&A
# ---------------------------------------------------------------------------


async def test_voice_transcribe_missing_key_is_unsupported():
    proc = MediaProcessor(None, None, _make_settings())
    res = await proc.transcribe_bytes(b"RIFF....WAVEfmt ")
    assert res["status"] == "unsupported"
    assert res["transcript"] == ""
    assert res["evidence"] is None


async def test_voice_transcribe_empty_payload_fails():
    proc = MediaProcessor(None, None, _make_settings(openai_api_key="sk-real-key"))
    res = await proc.transcribe_bytes(b"")
    assert res["status"] == "failed"
    assert res["evidence"] is None


async def test_voice_transcribe_with_mocked_whisper(monkeypatch):
    async def fake_normalize(data: bytes) -> bytes:
        return b"RIFF-normalized-wav"

    monkeypatch.setattr("services.media_processor.normalize_audio", fake_normalize)

    fake_llm = SimpleNamespace(
        audio=SimpleNamespace(
            transcriptions=SimpleNamespace(
                create=AsyncMock(return_value=SimpleNamespace(text="Vanakkam, remind me at 6 PM"))
            )
        )
    )
    proc = MediaProcessor(None, fake_llm, _make_settings(openai_api_key="sk-live-mock"))
    res = await proc.transcribe_bytes(b"raw-ogg-bytes")
    assert res["status"] == "success"
    assert "Vanakkam" in res["transcript"]
    assert res["provider_reference"] == "openai"
    assert res["evidence"]["provider"] == "openai"


async def test_image_ocr_and_qa_missing_key_is_unsupported():
    proc = MediaProcessor(None, None, _make_settings())
    res = await proc.extract_image_bytes(b"png-bytes", "image/png")
    assert res["status"] == "unsupported"
    assert "missing" in res["error"].lower()


async def test_image_ocr_and_qa_with_mocked_gemini():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        prompt_text = body["contents"][0]["parts"][0]["text"]
        if "OCR" in prompt_text or "Extract" in prompt_text:
            reply = "TNEB Bill Amount: Rs 450"
        else:
            reply = "The bill amount is Rs 450."
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": reply}]}}]},
        )

    async with _mock_http_client(handler) as client:
        proc = MediaProcessor(
            None,
            None,
            _make_settings(gemini_api_key="gem-live-mock"),
            http_client=client,
        )
        ocr_res = await proc.extract_image_bytes(b"fake-png", "image/png")
        qa_res = await proc.answer_image_question(b"fake-png", "image/png", "How much is the bill?")

    assert ocr_res["status"] == "success"
    assert "450" in ocr_res["text"]
    assert ocr_res["evidence"]["mode"] == "ocr"
    assert qa_res["status"] == "success"
    assert "450" in qa_res["text"]
    assert qa_res["evidence"]["mode"] == "qa"


async def test_pdf_qa_and_summarize_local_fallback_and_validation():
    empty_res = await answer_pdf_question("   ", "What is the due date?")
    assert empty_res["status"] == "failed"

    no_q = await answer_pdf_question("Invoice total is Rs 1200 due on Friday.", "")
    assert no_q["status"] == "failed"

    pdf_text = (
        "Third Hand Electricity Statement. "
        "The total due amount is Rs 1,250 for April. "
        "Payment deadline is 15 May 2026."
    )
    qa_res = await answer_pdf_question(pdf_text, "What is the payment deadline?", settings=_make_settings())
    assert qa_res["status"] == "success"
    assert "15 May 2026" in qa_res["answer"]
    assert qa_res["evidence"]["method"] == "local_extractive"
    assert qa_res["provider_reference"] == "local_extractive"

    sum_res = await summarize_pdf_text(pdf_text, settings=_make_settings())
    assert sum_res["status"] == "success"
    assert sum_res["summary"]


# ---------------------------------------------------------------------------
# 2. Live Search with Sources
# ---------------------------------------------------------------------------


async def test_live_search_unconfigured_is_unsupported():
    res = await live_search(_make_settings(), "latest Tamil movies in Chennai")
    assert res["status"] == "unsupported"
    assert res["sources"] == []


async def test_live_search_returns_normalized_sources():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.tavily.com"
        return httpx.Response(
            200,
            json={
                "answer": "Coolie and Good Bad Ugly are running in Chennai.",
                "results": [
                    {
                        "title": "Chennai Showtimes",
                        "url": "https://example.com/showtimes",
                        "content": "Movies running this week",
                    },
                    {
                        "title": "Invalid URL Should Be Filtered",
                        "url": "ftp://bad.example.com/item",
                    },
                ],
            },
        )

    async with _mock_http_client(handler) as client:
        res = await live_search(
            _make_settings(tavily_api_key="tvly-live-mock"),
            "movies running in Chennai",
            client=client,
        )

    assert res["status"] == "success"
    assert res["provider"] == "tavily"
    assert len(res["sources"]) == 1
    assert res["sources"][0]["title"] == "Chennai Showtimes"
    assert res["sources"][0]["url"] == "https://example.com/showtimes"


async def test_live_search_no_grounded_sources_fails():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"answer": "Unsure", "results": []})

    async with _mock_http_client(handler) as client:
        res = await live_search(
            _make_settings(tavily_api_key="tvly-live-mock"),
            "obscure query",
            client=client,
        )

    assert res["status"] == "failed"
    assert res["sources"] == []


# ---------------------------------------------------------------------------
# 3. Reminders (IST default, recurring, list/edit/cancel, proof)
# ---------------------------------------------------------------------------


def test_reminders_ist_default_recurring_list_edit_cancel_and_fire():
    state: dict = {}
    now = datetime(2026, 5, 10, 4, 0, tzinfo=timezone.utc)  # 09:30 IST

    # Relative Tamil/Tanglish parsing in default Asia/Kolkata
    parsed = parse_relative_reminder_time("naalaiku kaalai", now=now)
    assert parsed is not None
    _, local_dt = parsed
    assert str(local_dt.tzinfo) == "Asia/Kolkata"
    assert local_dt.hour == 8 and local_dt.minute == 0

    # Schedule recurring daily reminder with IST default and structured proof
    r1 = schedule_reminder(
        state,
        title="Drink water",
        due_at="2026-05-10 10:00",
        recurrence="daily",
        now=now,
    )
    assert r1["status"] == "success"
    assert r1["reminder"]["timezone"] == "Asia/Kolkata"
    assert r1["reminder"]["recurrence"] == "daily"
    assert r1["provider_reference"].startswith("local-schedule:rem_")
    assert "Asia/Kolkata" in r1["evidence"]

    # Schedule one-off reminder
    r2 = schedule_reminder(
        state,
        title="Pay TNEB bill",
        due_at="2026-05-10 11:00",
        recurrence="once",
        now=now,
    )
    assert r2["status"] == "success"
    assert r2["reminder"]["recurrence"] is None

    # Invalid recurrence fails honestly
    bad = schedule_reminder(state, title="Bad", due_at="2026-05-10 12:00", recurrence="hourly", now=now)
    assert bad["status"] == "failed"
    assert bad["evidence"] is None

    # List reminders
    listed = list_reminders(state)
    assert listed["status"] == "success"
    assert listed["timezone"] == "Asia/Kolkata"
    assert listed["count"] == 2

    # Edit reminder
    rem2_id = r2["reminder"]["id"]
    edited = edit_reminder(state, rem2_id, title="Pay TNEB bill online", now=now)
    assert edited["status"] == "success"
    assert edited["reminder"]["title"] == "Pay TNEB bill online"
    assert edited["provider_reference"]

    # Fire due reminders at 10:15 IST (04:45 UTC): r1 fires and advances +1 day, r2 still pending
    fire_time = datetime(2026, 5, 10, 4, 45, tzinfo=timezone.utc)
    fired = fire_due_reminders(state, now=fire_time)
    assert len(fired) == 1
    assert fired[0]["title"] == "Drink water"
    assert state["reminders"][0]["status"] == "pending"  # recurring advanced
    assert state["reminders"][0]["time"] > fire_time.timestamp()

    # Cancel second reminder
    cancelled = cancel_reminder(state, rem2_id)
    assert cancelled["status"] == "success"
    assert cancelled["reminder"]["status"] == "cancelled"
    assert list_reminders(state)["count"] == 1


# ---------------------------------------------------------------------------
# 4. Daily Briefing (Real Data Only)
# ---------------------------------------------------------------------------


def test_daily_briefing_real_data_only_and_weather_unavailable():
    now = datetime(2026, 5, 10, 5, 0, tzinfo=timezone.utc)  # 10:30 IST
    state = {
        "profile": {
            "language": "tanglish",
            "tasks": ["Buy milk", "Call Appa"],
            "reminders": [
                {
                    "id": "rem_1",
                    "title": "Take medicine",
                    "time": (now - timedelta(minutes=10)).timestamp(),
                    "timezone": "Asia/Kolkata",
                    "status": "pending",
                }
            ],
        }
    }
    briefing = build_daily_briefing(state, settings=_make_settings(), now=now, enable_open_meteo=False)
    assert briefing["status"] == "success"
    assert briefing["timezone"] == "Asia/Kolkata"
    assert briefing["weather"]["status"] == "unavailable"
    assert briefing["tasks"] == ["Buy milk", "Call Appa"]
    assert len(briefing["due_reminders"]) == 1
    assert "Take medicine" in briefing["summary"]
    assert len(briefing["summary"]) <= 1200


def test_daily_briefing_with_mocked_open_meteo(monkeypatch):
    def fake_fetch(loc, enable_open_meteo=None):
        return {
            "status": "success",
            "city": "Chennai",
            "temperature_c": 33.4,
            "precipitation_mm": 0.0,
            "source": "open-meteo",
        }

    monkeypatch.setattr("services.daily_briefing.fetch_open_meteo_weather", fake_fetch)
    state = {"profile": {"pending_city": "Chennai", "language": "english", "tasks": []}}
    briefing = build_daily_briefing(state, enable_open_meteo=True)
    assert briefing["weather"]["status"] == "success"
    assert "33.4 °C" in briefing["summary"]
    assert briefing["evidence"]["weather_source"] == "open-meteo"


# ---------------------------------------------------------------------------
# 5. Maps Key-Missing Honesty
# ---------------------------------------------------------------------------


async def test_maps_key_missing_honesty():
    scout = LocalScoutTool(_make_settings(google_places_api_key=None), client=AsyncMock())
    res = await scout.search_nearby_places("pharmacy", 13.0827, 80.2707, profile={"language": "english"})
    assert res["status"] == "unconfigured"
    assert res["key_missing"] is True
    assert res["is_sample"] is True
    assert "key missing" in res["message"].lower()


async def test_maps_live_google_places_when_configured():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "places": [
                    {
                        "id": "plc_1",
                        "displayName": {"text": "Apollo Pharmacy"},
                        "formattedAddress": "Anna Nagar, Chennai",
                    }
                ]
            },
        )

    async with _mock_http_client(handler) as client:
        scout = LocalScoutTool(_make_settings(google_places_api_key="AIza-mock-key"), client=client)
        res = await scout.search_nearby_places("pharmacy", 13.0827, 80.2707)

    assert res["status"] == "success"
    assert res["key_missing"] is False
    assert res["is_sample"] is False
    assert res["source"] == "Google Places"
    assert len(res["places"]) == 1


# ---------------------------------------------------------------------------
# 6. Smart Tools (calc, unit, currency, draft)
# ---------------------------------------------------------------------------


def test_smart_tools_safe_calculate_and_units():
    assert safe_calculate("15% of 200")["result"] == 30
    assert safe_calculate("2 lakh + 50k")["result"] == 250000
    assert safe_calculate("1 crore / 2")["result"] == 5000000
    assert safe_calculate("10 / 0")["status"] == "failed"
    assert safe_calculate("__import__('os').system('echo hi')")["status"] == "failed"

    u1 = convert_units(1, "ground", "sqft")
    assert u1["status"] == "success"
    assert u1["result"] == 2400.0

    u2 = convert_units(100, "cent", "acre")
    assert u2["status"] == "success"
    assert u2["result"] == 1.0


async def test_smart_tools_currency_online_and_offline_honesty():
    def ok_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"amount": 100.0, "base": "USD", "date": "2026-05-10", "rates": {"INR": 8400.0}},
        )

    async with _mock_http_client(ok_handler) as client:
        res = await convert_currency(100, "USD", "rs", client=client)
    assert res["status"] == "success"
    assert res["to_currency"] == "INR"
    assert res["result"] == 8400.0

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "down"})

    async with _mock_http_client(fail_handler) as client:
        err = await convert_currency(100, "USD", "INR", client=client)
    assert err["status"] == "failed"


def test_smart_tools_draft_message_multilingual():
    en = draft_message("leave request", recipient="Manager", tone="formal", language="english", channel="email")
    assert en["status"] == "success"
    assert en["subject"].startswith("Regarding:")
    assert "Dear Manager," in en["draft"]

    ta = draft_message("சந்திப்பு", language="tamil")
    assert ta["status"] == "success"
    assert "வணக்கம்" in ta["draft"]

    tg = draft_message("meeting", recipient="Karthik", language="tanglish")
    assert tg["status"] == "success"
    assert "Karthik" in tg["draft"]


# ---------------------------------------------------------------------------
# 7. Handoff & UPI ("unpaid until you complete it")
# ---------------------------------------------------------------------------


def test_upi_payment_request_honesty_and_validation():
    res = create_upi_payment_request(
        payee_vpa="merchant@okicici",
        payee_name="Saravana Stores",
        amount=499.5,
        note="Grocery order",
    )
    assert res["status"] == "handoff_required"
    assert res["executed"] is False
    assert res["payment_status"] == "unpaid"
    assert res["status_label"] == "unpaid until you complete it"
    assert "unpaid until you complete it" in res["prepared_summary"].lower()
    assert "unpaid until you complete it" in res["disclaimer"].lower()
    assert res["upi_link"].startswith("upi://pay?")
    assert "cu=INR" in res["upi_link"]

    bad_vpa = create_upi_payment_request("not-a-vpa", "Shop", 100)
    assert bad_vpa["status"] == "failed"
    bad_amt = create_upi_payment_request("shop@okaxis", "Shop", -10)
    assert bad_amt["status"] == "failed"
    bad_curr = create_upi_payment_request("shop@okaxis", "Shop", 10, currency="USD")
    assert bad_curr["status"] == "unsupported"


def test_action_handoff_never_claims_executed():
    wa = create_action_handoff("whatsapp_message", "Send update", {"phone": "+91 9876543210", "text": "Hi"})
    assert wa["status"] == "handoff_required"
    assert wa["executed"] is False
    assert wa["official_url"].startswith("https://wa.me/919876543210")

    tneb = create_action_handoff("tneb_pay", "Pay electricity bill")
    assert tneb["status"] == "handoff_required"
    assert tneb["executed"] is False
    assert "tnebnet.org" in tneb["official_url"]


# ---------------------------------------------------------------------------
# 8. Orchestrator Phase 3 Tool Schemas & WhatsApp Sanitizer
# ---------------------------------------------------------------------------


def test_orchestrator_phase3_tools_and_whatsapp_sanitizer():
    names = {t["function"]["name"] for t in tool_schemas()}
    expected_phase3 = {
        "live_search",
        "smart_calculate",
        "convert_units",
        "convert_currency",
        "translate_text",
        "draft_message",
        "create_action_handoff",
        "create_upi_payment_request",
        "daily_briefing",
        "manage_reminders",
    }
    assert expected_phase3.issubset(names)

    sanitized = _sanitize_whatsapp_markdown("### Morning Update\n**Task 1** done")
    assert "###" not in sanitized
    assert "**" not in sanitized
    assert "*Morning Update:*" in sanitized
    assert "*Task 1*" in sanitized
    assert len(_sanitize_whatsapp_markdown("a" * 4000)) <= 3500
