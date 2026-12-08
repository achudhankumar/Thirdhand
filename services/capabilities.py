"""Central capability registry and structured action result contract for Third Hand AI."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class CapabilityStatus(str, Enum):
    """Honest runtime support level for a Third Hand AI feature or tool."""

    REAL = "REAL"
    PARTIAL = "PARTIAL"
    UNSUPPORTED = "UNSUPPORTED"


VALID_ACTION_STATUSES = frozenset({"success", "failed", "pending", "unsupported"})


@dataclass(frozen=True)
class CapabilityEntry:
    """Metadata describing a single feature or tool's real capabilities."""

    name: str
    status: CapabilityStatus
    description: str
    requirement: str = ""
    module: str = ""

    def to_dict(self) -> dict[str, str]:
        data = asdict(self)
        data["status"] = self.status.value
        return data


CAPABILITY_REGISTRY: dict[str, CapabilityEntry] = {
    # Core messaging, orchestration & memory
    "whatsapp_webhook_and_reply": CapabilityEntry(
        name="whatsapp_webhook_and_reply",
        status=CapabilityStatus.REAL,
        description="Receives Meta WhatsApp Cloud API webhooks and sends replies to the inbound sender within the 24-hour window.",
        requirement="META_ACCESS_TOKEN, META_PHONE_NUMBER_ID, META_VERIFY_TOKEN, META_APP_SECRET",
        module="services/whatsapp_client.py",
    ),
    "llm_chat_orchestration": CapabilityEntry(
        name="llm_chat_orchestration",
        status=CapabilityStatus.REAL,
        description="Multi-language conversational orchestration and tool routing via OpenAI or Gemini.",
        requirement="OPENAI_API_KEY or GEMINI_API_KEY",
        module="services/llm_orchestrator.py",
    ),
    "voice_transcription": CapabilityEntry(
        name="voice_transcription",
        status=CapabilityStatus.REAL,
        description="Transcribes inbound WhatsApp voice notes using OpenAI Whisper or Gemini.",
        requirement="OPENAI_API_KEY or GEMINI_API_KEY",
        module="services/media_processor.py",
    ),
    "image_vision_analysis": CapabilityEntry(
        name="image_vision_analysis",
        status=CapabilityStatus.REAL,
        description="Analyzes inbound images using multimodal LLM vision.",
        requirement="OPENAI_API_KEY or GEMINI_API_KEY",
        module="services/media_processor.py",
    ),
    "pdf_analysis": CapabilityEntry(
        name="pdf_analysis",
        status=CapabilityStatus.REAL,
        description="Extracts text from inbound PDF documents for summarization and Q&A.",
        requirement="pypdf / pdf worker",
        module="services/pdf_processor.py",
    ),
    "reminders_and_memory": CapabilityEntry(
        name="reminders_and_memory",
        status=CapabilityStatus.REAL,
        description="Persists user sessions, language preferences, and scheduled reminders.",
        requirement="ASTRA_DB_API_ENDPOINT & ASTRA_DB_APPLICATION_TOKEN (or local fallback in dev)",
        module="services/global_features.py",
    ),
    # Visual & media tools
    "generate_visual_diagram": CapabilityEntry(
        name="generate_visual_diagram",
        status=CapabilityStatus.REAL,
        description="Renders Mermaid diagrams and Chart.js charts to PNG images via mermaid.ink and QuickChart.",
        requirement="Outbound HTTPS access to mermaid.ink / quickchart.io",
        module="services/tools/diagram_tool.py",
    ),
    "generate_ai_image": CapabilityEntry(
        name="generate_ai_image",
        status=CapabilityStatus.PARTIAL,
        description="Generates AI images via Hugging Face FLUX.1, NVIDIA NIM, OpenAI DALL-E 3, or Pollinations; fails honestly if all providers fail.",
        requirement="HF_TOKEN, NVIDIA_API_KEY, or OPENAI_API_KEY (or Pollinations reachability)",
        module="services/tools/diagram_tool.py",
    ),
    "download_media_link": CapabilityEntry(
        name="download_media_link",
        status=CapabilityStatus.PARTIAL,
        description="Resolves direct media download links for supported YouTube/Instagram URLs; depends on external extractor availability.",
        requirement="External media extractor / yt-dlp availability",
        module="services/tools/media_dl_tool.py",
    ),
    # Search, local, transit & utilities
    "live_search": CapabilityEntry(
        name="live_search",
        status=CapabilityStatus.PARTIAL,
        description="Performs live web search via Tavily or Gemini grounding with source links; fails honestly when unconfigured or no sources found.",
        requirement="TAVILY_API_KEY or GEMINI_API_KEY",
        module="services/tools/live_search.py",
    ),
    "smart_calculate": CapabilityEntry(
        name="smart_calculate",
        status=CapabilityStatus.REAL,
        description="Evaluates arithmetic expressions safely via AST (no eval), supporting Indian units (lakh/crore) and percentages.",
        requirement="None (local deterministic calculation)",
        module="services/tools/smart_tools.py",
    ),
    "convert_units": CapabilityEntry(
        name="convert_units",
        status=CapabilityStatus.REAL,
        description="Converts length, weight, volume, area (including cent/ground), data, time, and temperature units locally.",
        requirement="None (local deterministic conversion)",
        module="services/tools/smart_tools.py",
    ),
    "convert_currency": CapabilityEntry(
        name="convert_currency",
        status=CapabilityStatus.PARTIAL,
        description="Converts currencies using live free rates (Frankfurter / Open-ER); returns honest failure when offline.",
        requirement="Outbound HTTPS access to Frankfurter / Open-ER API",
        module="services/tools/smart_tools.py",
    ),
    "translate_text": CapabilityEntry(
        name="translate_text",
        status=CapabilityStatus.PARTIAL,
        description="Translates text via free MyMemory API; returns honest failure when offline or unsupported.",
        requirement="Outbound HTTPS access to MyMemory API",
        module="services/tools/smart_tools.py",
    ),
    "draft_message": CapabilityEntry(
        name="draft_message",
        status=CapabilityStatus.REAL,
        description="Drafts WhatsApp messages or emails in English, Tamil, or Tanglish without sending them.",
        requirement="None (local text generation)",
        module="services/tools/smart_tools.py",
    ),
    "create_action_handoff": CapabilityEntry(
        name="create_action_handoff",
        status=CapabilityStatus.REAL,
        description="Creates safe official deep-link handoffs with a prepared summary (never claims action is completed).",
        requirement="None (user completes action in official app/site)",
        module="services/tools/handoff_tool.py",
    ),
    "create_upi_payment_request": CapabilityEntry(
        name="create_upi_payment_request",
        status=CapabilityStatus.REAL,
        description="Generates a standard upi://pay?... payment request link explicitly labelled unpaid until you complete it.",
        requirement="Valid payee UPI VPA (name@bank), positive INR amount",
        module="services/tools/handoff_tool.py",
    ),
    "daily_briefing": CapabilityEntry(
        name="daily_briefing",
        status=CapabilityStatus.PARTIAL,
        description="Builds an on-request daily briefing combining real Open-Meteo weather (when enabled) with user tasks and reminders.",
        requirement="ENABLE_OPEN_METEO=true for live weather; user location/pincode",
        module="services/daily_briefing.py",
    ),
    "manage_reminders": CapabilityEntry(
        name="manage_reminders",
        status=CapabilityStatus.REAL,
        description="Schedules, lists, edits, and cancels one-off or recurring (daily/weekly/weekdays) reminders defaulting to Asia/Kolkata (IST).",
        requirement="Per-user session storage",
        module="services/global_support/schedule.py",
    ),
    "google_calendar": CapabilityEntry(
        name="google_calendar",
        status=CapabilityStatus.PARTIAL,
        description="Creates and lists Google Calendar events via Google Calendar v3 REST API with explicit user approval and verified event ID receipt.",
        requirement="GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, Google OAuth consent, and explicit user confirmation",
        module="services/integrations/google_calendar.py",
    ),
    "gmail_drafts": CapabilityEntry(
        name="gmail_drafts",
        status=CapabilityStatus.PARTIAL,
        description="Creates Gmail drafts via Gmail v1 REST API with explicit user approval and verified draft ID receipt (never sends emails automatically).",
        requirement="GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, Google OAuth consent, and explicit user confirmation",
        module="services/integrations/gmail_drafts.py",
    ),
    "privacy_controls": CapabilityEntry(
        name="privacy_controls",
        status=CapabilityStatus.REAL,
        description="Exports user session/tasks/reminders and deletes user data across memory, inbox, and masked audit logs.",
        requirement="Per-user session storage",
        module="services/privacy.py",
    ),
    "admin_inbox_controls": CapabilityEntry(
        name="admin_inbox_controls",
        status=CapabilityStatus.REAL,
        description="Allows configured owner/admin sender IDs to inspect non-PII inbox counts and pause/resume worker claiming.",
        requirement="Configured admin/owner sender IDs",
        module="database/inbox.py",
    ),
    "search_nearby_places": CapabilityEntry(
        name="search_nearby_places",
        status=CapabilityStatus.PARTIAL,
        description="Searches nearby places via Google Places API when configured; unconfigured fallback entries are labeled as sample/estimate.",
        requirement="GOOGLE_PLACES_API_KEY",
        module="services/tools/local_scout_tool.py",
    ),
    "check_tneb_bill_status": CapabilityEntry(
        name="check_tneb_bill_status",
        status=CapabilityStatus.PARTIAL,
        description="Calculates TNEB/TANGEDCO bi-monthly tariff slabs locally; live consumer bill lookup requires official portal handoff.",
        requirement="Units consumed (official TNEB portal for live account balance)",
        module="services/tools/local_scout_tool.py",
    ),
    "find_generic_medicine": CapabilityEntry(
        name="find_generic_medicine",
        status=CapabilityStatus.PARTIAL,
        description="Looks up PMBJP Jan Aushadhi generic salt equivalents using local reference data and nearby pharmacy search.",
        requirement="Local reference catalog; GOOGLE_PLACES_API_KEY for live pharmacy locations",
        module="services/tools/local_scout_tool.py",
    ),
    "get_train_live_status": CapabilityEntry(
        name="get_train_live_status",
        status=CapabilityStatus.PARTIAL,
        description="Fetches live Indian Railways running status via RapidAPI when configured; fallback responses are labeled as sample/estimate.",
        requirement="RAPIDAPI_KEY",
        module="services/tools/transit_tool.py",
    ),
    "check_pnr": CapabilityEntry(
        name="check_pnr",
        status=CapabilityStatus.PARTIAL,
        description="Checks PNR status via RapidAPI when configured; otherwise returns honest unavailability/handoff.",
        requirement="RAPIDAPI_KEY",
        module="services/tools/transit_tool.py",
    ),
    "search_trains": CapabilityEntry(
        name="search_trains",
        status=CapabilityStatus.PARTIAL,
        description="Searches train routes via RapidAPI when configured; fallback schedules are labeled as sample/estimate.",
        requirement="RAPIDAPI_KEY",
        module="services/tools/transit_tool.py",
    ),
    "search_bus_routes": CapabilityEntry(
        name="search_bus_routes",
        status=CapabilityStatus.PARTIAL,
        description="Provides bus route guidance; static schedules are labeled as sample/estimate.",
        requirement="Live transit aggregator or official operator handoff",
        module="services/tools/transit_tool.py",
    ),
    "search_flights": CapabilityEntry(
        name="search_flights",
        status=CapabilityStatus.PARTIAL,
        description="Searches flight offers via Amadeus API when configured; fallback entries are labeled as sample/estimate.",
        requirement="AMADEUS_CLIENT_ID & AMADEUS_CLIENT_SECRET",
        module="services/tools/transit_tool.py",
    ),
    "search_bus_and_flight_options": CapabilityEntry(
        name="search_bus_and_flight_options",
        status=CapabilityStatus.PARTIAL,
        description="Combines bus and flight search results; unconfigured providers return sample/estimate labels.",
        requirement="AMADEUS_CLIENT_ID & AMADEUS_CLIENT_SECRET for live flights",
        module="services/tools/transit_tool.py",
    ),
    "compare_ecommerce_products": CapabilityEntry(
        name="compare_ecommerce_products",
        status=CapabilityStatus.PARTIAL,
        description="Compares e-commerce product listings; static/fallback prices and ratings are labeled as sample/estimate.",
        requirement="Live search/scraping provider for real-time prices",
        module="services/tools/shopping_tool.py",
    ),
    "serviceability_check": CapabilityEntry(
        name="serviceability_check",
        status=CapabilityStatus.PARTIAL,
        description="Checks pincode and locality metadata for supported regions.",
        requirement="Local pincode dataset / India Post API",
        module="services/tools/serviceability_engine.py",
    ),
    "booking": CapabilityEntry(
        name="booking",
        status=CapabilityStatus.PARTIAL,
        description="Tracks local draft booking slots and confirmation state; does not place real external orders or tickets.",
        requirement="Official merchant/partner API for real checkout",
        module="services/tools/booking_tool.py",
    ),
    "outbound_contact_messaging": CapabilityEntry(
        name="outbound_contact_messaging",
        status=CapabilityStatus.PARTIAL,
        description="Sends WhatsApp messages only within outbound safeguards (original sender, 24-hour window, approved templates, recipient consent).",
        requirement="META_ACCESS_TOKEN, META_PHONE_NUMBER_ID, and outbound safeguard compliance",
        module="services/tools/contact_messaging_agent.py",
    ),
    # Unsupported / handoff-only autonomous actions
    "zepto_grocery_order": CapabilityEntry(
        name="zepto_grocery_order",
        status=CapabilityStatus.UNSUPPORTED,
        description="Cannot place real Zepto grocery orders, assign riders, or generate live order IDs; provides official app/site handoff links.",
        requirement="Official Zepto partner API (not integrated)",
        module="services/tools/zepto_tool.py",
    ),
    "autonomous_commerce_checkout": CapabilityEntry(
        name="autonomous_commerce_checkout",
        status=CapabilityStatus.UNSUPPORTED,
        description="Cannot autonomously complete live e-commerce cart checkout or payment; returns honest status and official handoff.",
        requirement="Official merchant checkout API / user-driven browser checkout",
        module="services/tools/autonomous_commerce_agent.py",
    ),
    "movie_ticket_booking": CapabilityEntry(
        name="movie_ticket_booking",
        status=CapabilityStatus.UNSUPPORTED,
        description="Cannot lock real cinema seats or process ticket payments; provides official BookMyShow/District handoff links.",
        requirement="Official ticketing partner API (not integrated)",
        module="services/tools/movie_wizard.py",
    ),
    "platform_auth_connection": CapabilityEntry(
        name="platform_auth_connection",
        status=CapabilityStatus.UNSUPPORTED,
        description="Cannot establish live OAuth/session connections to third-party commerce apps in production.",
        requirement="Official OAuth2 / partner integration (not integrated)",
        module="services/tools/platform_auth_manager.py",
    ),
    "manage_cart": CapabilityEntry(
        name="manage_cart",
        status=CapabilityStatus.UNSUPPORTED,
        description="Automated cart management is not available; cart_automation module is not implemented.",
        requirement="Official merchant cart API (not integrated)",
        module="services/llm_orchestrator.py",
    ),
}


def get_capability(name: str) -> CapabilityEntry | None:
    """Return the CapabilityEntry for a given feature/tool name, or None."""
    return CAPABILITY_REGISTRY.get(name)


def list_capabilities(
    status: CapabilityStatus | str | None = None,
) -> dict[str, dict[str, str]]:
    """Return all registered capabilities, optionally filtered by status."""
    target_status = CapabilityStatus(status) if status is not None else None
    return {
        key: entry.to_dict()
        for key, entry in CAPABILITY_REGISTRY.items()
        if target_status is None or entry.status == target_status
    }


def is_supported(name: str) -> bool:
    """Return True if the capability is REAL or PARTIAL, False if UNSUPPORTED or unknown."""
    entry = CAPABILITY_REGISTRY.get(name)
    if entry is None:
        return False
    return entry.status in {CapabilityStatus.REAL, CapabilityStatus.PARTIAL}


def _has_non_empty_evidence(evidence: Any) -> bool:
    """Return True only when evidence carries concrete non-empty proof."""
    if evidence is None:
        return False
    if isinstance(evidence, str):
        return bool(evidence.strip())
    if isinstance(evidence, (dict, list, tuple, set)):
        return len(evidence) > 0
    return bool(evidence)


@dataclass
class ActionResult:
    """Structured truth-contract result for Third Hand AI actions."""

    status: str
    evidence: Any = None
    provider_reference: str | None = None
    message: str = ""
    handoff_url: str | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if self.status not in VALID_ACTION_STATUSES:
            raise ValueError(
                f"Invalid action status {self.status!r}; expected one of {sorted(VALID_ACTION_STATUSES)}"
            )
        if self.status == "success" and not _has_non_empty_evidence(self.evidence):
            raise ValueError("status='success' requires non-empty evidence")

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "success": self.status == "success",
            "evidence": self.evidence,
            "provider_reference": self.provider_reference,
            "message": self.message,
            "handoff_url": self.handoff_url,
            "error": self.error,
        }


def make_action_result(
    status: str,
    evidence: Any = None,
    provider_reference: str | None = None,
    *,
    message: str = "",
    handoff_url: str | None = None,
    error: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Build and validate a structured action result dictionary.

    Raises ValueError if status is invalid or if status=='success' without non-empty evidence.
    """
    result = ActionResult(
        status=status,
        evidence=evidence,
        provider_reference=provider_reference,
        message=message,
        handoff_url=handoff_url,
        error=error,
    ).to_dict()
    result.update(extra)
    return result


def validate_action_result(result: dict[str, Any]) -> bool:
    """Validate that a result dictionary satisfies the truth contract."""
    if not isinstance(result, dict):
        raise ValueError("Action result must be a dict")
    status = result.get("status")
    if status not in VALID_ACTION_STATUSES:
        raise ValueError(
            f"Invalid action status {status!r}; expected one of {sorted(VALID_ACTION_STATUSES)}"
        )
    if status == "success" and not _has_non_empty_evidence(result.get("evidence")):
        raise ValueError("status='success' requires non-empty evidence")
    return True
