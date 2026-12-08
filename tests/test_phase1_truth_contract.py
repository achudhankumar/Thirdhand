"""Phase 1 Truth Contract verification tests."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from config.settings import Settings
from services.capabilities import (
    CAPABILITY_REGISTRY,
    CapabilityStatus,
    make_action_result,
    validate_action_result,
)
from services.tools.contact_messaging_agent import ContactMessagingAgent
from services.tools.diagram_tool import VisualDiagramTool
from services.tools.live_web_browser_engine import LiveWebBrowserEngine
from services.tools.movie_wizard import handle_movie_wizard_step
from services.tools.platform_auth_manager import PlatformAuthManager
from services.tools.zepto_tool import format_zepto_confirmed_card

BANNED_SUCCESS_PHRASES = (
    "order placed",
    "ticket booked",
    "seats locked",
    "message delivered",
    "rider assigned",
    "connected",
    "cart ready",
)


def _assert_no_banned_success_phrases(text: str, *, context: str) -> None:
    lowered = text.casefold()
    for phrase in BANNED_SUCCESS_PHRASES:
        assert phrase not in lowered, f"Banned success phrase {phrase!r} found in {context}: {text!r}"


def test_capabilities_registry_and_action_result_contract():
    assert CAPABILITY_REGISTRY, "CAPABILITY_REGISTRY must not be empty"
    valid_statuses = {
        CapabilityStatus.REAL,
        CapabilityStatus.PARTIAL,
        CapabilityStatus.UNSUPPORTED,
    }
    for name, entry in CAPABILITY_REGISTRY.items():
        assert entry.name == name
        assert entry.status in valid_statuses
        assert entry.description.strip()

    with pytest.raises(ValueError, match="non-empty evidence"):
        make_action_result("success", evidence=None)
    with pytest.raises(ValueError, match="non-empty evidence"):
        make_action_result("success", evidence="")
    with pytest.raises(ValueError, match="non-empty evidence"):
        validate_action_result({"status": "success", "evidence": {}})

    ok = make_action_result(
        "success",
        evidence={"id": "wamid.123"},
        provider_reference="wamid.123",
    )
    assert validate_action_result(ok) is True
    assert ok["success"] is True

    unsupported = make_action_result("unsupported", evidence=None)
    assert validate_action_result(unsupported) is True
    assert unsupported["success"] is False


def test_settings_has_nvidia_api_key_and_validates_production(tmp_path):
    profiles = tmp_path / "profiles.json"
    profiles.write_text("[]", encoding="utf-8")

    s = Settings(
        _env_file=None,
        environment="production",
        astra_db_api_endpoint="https://example.apps.astra.datastax.com",
        astra_db_application_token="test-token",
        session_hash_key="a" * 32,
        openai_api_key=SecretStr("test-openai"),
        meta_access_token="test-meta",
        meta_verify_token="test-verify",
        meta_app_secret="test-secret",
        meta_phone_number_id="123456",
        meta_api_version="v23.0",
        booking_profiles_path=str(profiles),
        inbox_path=str(tmp_path / "inbox.sqlite3"),
    )
    assert hasattr(s, "nvidia_api_key")
    assert s.nvidia_api_key.get_secret_value() == ""
    s.validate_startup()

    # Also verify nvidia_api_key alone satisfies the LLM credential check without AttributeError
    s_nvidia = s.model_copy(
        update={
            "openai_api_key": SecretStr(""),
            "gemini_api_key": SecretStr(""),
            "nvidia_api_key": SecretStr("nvapi-test-key"),
        }
    )
    s_nvidia.validate_startup()


def test_llm_orchestrator_has_no_broken_cart_automation_import():
    orch_path = Path(__file__).resolve().parent.parent / "services" / "llm_orchestrator.py"
    source = orch_path.read_text(encoding="utf-8")
    assert "cart_automation" not in source

    tree = ast.parse(source, filename=str(orch_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "cart_automation" not in alias.name
        elif isinstance(node, ast.ImportFrom):
            assert "cart_automation" not in (node.module or "")


@pytest.mark.asyncio
async def test_zepto_tool_no_fake_success():
    res = format_zepto_confirmed_card(
        {"items": [{"name": "Milk", "quantity": 2}], "locality": "Trichy"},
        lang="english",
    )
    assert res["status"] == "unsupported"
    assert res["evidence"] is None
    assert res["provider_reference"] is None
    _assert_no_banned_success_phrases(res["reply"], context="zepto_tool")


@pytest.mark.asyncio
async def test_live_web_browser_engine_no_fake_cart_success(monkeypatch):
    class _BrokenPlaywright:
        async def __aenter__(self):
            raise RuntimeError("Chromium unavailable in offline test")

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(
        "services.tools.live_web_browser_engine.async_playwright",
        lambda: _BrokenPlaywright(),
    )
    res = await LiveWebBrowserEngine.execute_live_cart_automation(
        user_id="u1",
        platform_id="zepto",
        restaurant_name="Local Store",
        dish_name="Milk",
    )
    assert res["status"] in {"failed", "unsupported"}
    assert res.get("evidence") is None
    assert res.get("status") != "item_added_to_live_cart"
    _assert_no_banned_success_phrases(str(res), context="live_web_browser_engine")


@pytest.mark.asyncio
async def test_movie_wizard_no_fake_booking(memory):
    session = SimpleNamespace(
        profile={"language": "english", "pincode": "620018", "place": "Tiruchirappalli"},
        location=None,
    )
    res = await handle_movie_wizard_step(session, "u1", "Book movie ticket", memory)
    assert res is not None
    assert res["status"] == "unsupported"
    assert res["evidence"] is None
    assert res["provider_reference"] is None
    _assert_no_banned_success_phrases(res["text"], context="movie_wizard")


@pytest.mark.asyncio
async def test_contact_messaging_agent_no_fake_delivery():
    failing_wa = AsyncMock()
    failing_wa.send_text = AsyncMock(side_effect=RuntimeError("Meta API 500"))

    res = await ContactMessagingAgent.process_contact_request(
        user_id="919876543210",
        query="Message 919876543210 Hello",
        session_profile={"last_inbound_ts": 10**12},
        whatsapp_client=failing_wa,
        user_lang="english",
    )
    assert res["status"] in {"failed", "unsupported"}
    assert res["evidence"] is None
    assert res["provider_reference"] is None
    _assert_no_banned_success_phrases(res["reply"], context="contact_messaging_agent")


@pytest.mark.asyncio
async def test_diagram_tool_no_fake_success_on_provider_failure(monkeypatch):
    import httpx

    class _OfflineClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, *args, **kwargs):
            raise httpx.ConnectError("offline")

        async def get(self, *args, **kwargs):
            raise httpx.ConnectError("offline")

        async def aclose(self):
            pass

    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr("services.tools.diagram_tool.httpx.AsyncClient", _OfflineClient)

    tool = VisualDiagramTool()
    res = await tool.generate_ai_art_image("a red bicycle")
    assert res["success"] is False
    assert res["status"] == "failed"
    assert res["evidence"] is None
    assert not res.get("image_url")
    _assert_no_banned_success_phrases(str(res), context="diagram_tool")


def test_platform_auth_manager_no_fake_connected_state(tmp_path, monkeypatch):
    auth_file = tmp_path / "auth.json"
    monkeypatch.setattr("services.tools.platform_auth_manager.DATA_DIR", tmp_path)
    monkeypatch.setattr("services.tools.platform_auth_manager.AUTH_STORE_FILE", auth_file)

    with pytest.raises(ValueError):
        PlatformAuthManager.save_session("u1", "zepto")

    assert PlatformAuthManager.is_logged_in("u1", "zepto") is False

    prompt = PlatformAuthManager.build_login_prompt(
        "u1",
        {"platform_id": "zepto", "name": "Zepto", "web_url": "https://www.zeptonow.com"},
        user_lang="english",
    )
    assert prompt["status"] == "awaiting_login"
    assert prompt["evidence"] is None
    assert all("auth_mock_demo" not in b["id"] for b in prompt["buttons"])
    _assert_no_banned_success_phrases(prompt["reply"], context="platform_auth_manager")
