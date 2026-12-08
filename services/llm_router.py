"""Thirdhand System Prompt, Station Code Mapper & LLM Router (Playbook Section 6.B)."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Awaitable, Callable

import httpx

from services.capabilities import make_action_result
from services.llm_orchestrator import (
    SYSTEM_PROMPT,
    LLMOrchestrator,
    normalize_audio,
    tool_schemas,
)
from services.tools.transit_tool import AIRPORTS, STATIONS, airport_code, station_code

logger = logging.getLogger(__name__)

THIRDHAND_SYSTEM_PROMPT = SYSTEM_PROMPT

# Alias LLMRouter to LLMOrchestrator so imports from either module name work seamlessly
LLMRouter = LLMOrchestrator

KNOWN_GOOD_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
    "gemini-3-flash",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash-lite",
    "gemini-2.5-pro",
    "gemini-1.5-flash",
    "gemini-1.5-pro",
)
DEFAULT_FALLBACK_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
)
GEMINI_MODEL_PATTERN = re.compile(
    r"^gemini-(?:(?:1\.5|2\.0|2\.5|3(?:\.\d+)?)-(?:flash|pro)(?:-lite|-exp|-\d{3})?|flash(?:-lite)?-latest)$"
)

TRANSIENT_STATUS_CODES: frozenset[int] = frozenset({429, 502, 503, 504})
MODEL_REJECTED_STATUS_CODES: frozenset[int] = frozenset({400, 404})


class AIModelRejectedError(RuntimeError):
    """Raised when an AI provider rejects a model name (HTTP 400/404)."""

    def __init__(self, message: str, status_code: int = 404) -> None:
        super().__init__(message)
        self.status_code = status_code


class AITransientError(RuntimeError):
    """Raised when an AI provider fails transiently (429/502/503/504/timeout)."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def is_valid_gemini_model(model_name: str | None) -> bool:
    """Return True if model_name matches a known-good Gemini model or pattern."""
    if not model_name or not isinstance(model_name, str):
        return False
    cleaned = model_name.strip()
    if cleaned in KNOWN_GOOD_GEMINI_MODELS:
        return True
    return bool(GEMINI_MODEL_PATTERN.match(cleaned))


def resolve_gemini_model(
    configured_model: str | None,
    fallback: str = "gemini-3.5-flash-lite",
) -> str:
    """Return configured_model if valid, otherwise fall back to a known-good model."""
    if is_valid_gemini_model(configured_model):
        return str(configured_model).strip()
    logger.warning(
        "Invalid or unsupported Gemini model %r; falling back to %s",
        configured_model,
        fallback,
    )
    if is_valid_gemini_model(fallback):
        return fallback
    return DEFAULT_FALLBACK_GEMINI_MODELS[0]


def get_gemini_candidate_models(configured_model: str | None) -> list[str]:
    """Return ordered, deduplicated Gemini models to try (primary + fallbacks)."""
    primary = resolve_gemini_model(configured_model)
    candidates = [primary]
    for fb in DEFAULT_FALLBACK_GEMINI_MODELS:
        if fb not in candidates:
            candidates.append(fb)
    return candidates


def _extract_status_code(exc_or_status: Any) -> int | None:
    if isinstance(exc_or_status, int):
        return exc_or_status
    for attr in ("status_code", "code"):
        val = getattr(exc_or_status, attr, None)
        if isinstance(val, int):
            return val
    resp = getattr(exc_or_status, "response", None)
    if resp is not None and isinstance(getattr(resp, "status_code", None), int):
        return int(resp.status_code)
    return None


def is_transient_ai_error(exc_or_status: Any) -> bool:
    """Return True for transient HTTP/network failures (429/502/503/504/timeout)."""
    if isinstance(
        exc_or_status,
        (
            AITransientError,
            httpx.TimeoutException,
            httpx.NetworkError,
            asyncio.TimeoutError,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return True
    code = _extract_status_code(exc_or_status)
    if code in TRANSIENT_STATUS_CODES:
        return True
    msg = str(exc_or_status).lower()
    return any(
        token in msg
        for token in ("429", "503", "502", "504", "rate limit", "timeout", "timed out", "temporarily unavailable")
    )


def is_model_rejected_error(exc_or_status: Any) -> bool:
    """Return True when the provider rejects the model name (HTTP 400/404)."""
    if isinstance(exc_or_status, AIModelRejectedError):
        return True
    code = _extract_status_code(exc_or_status)
    if code in MODEL_REJECTED_STATUS_CODES:
        return True
    msg = str(exc_or_status).lower()
    return any(
        token in msg
        for token in ("model not found", "not found for api version", "invalid model", "unsupported model")
    )


async def retry_with_backoff(
    fn: Callable[[], Awaitable[Any]],
    *,
    max_retries: int = 3,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Any:
    """Execute async fn with exponential backoff on transient AI provider errors."""
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            return await fn()
        except Exception as exc:
            last_exc = exc
            if is_model_rejected_error(exc) or not is_transient_ai_error(exc):
                raise
            if attempt >= max_retries:
                break
            delay = min(base_delay * (2**attempt), max_delay)
            logger.warning(
                "Transient AI provider error (attempt %d/%d): %s; retrying in %.2fs",
                attempt + 1,
                max_retries + 1,
                exc,
                delay,
            )
            await sleep_fn(delay)
    assert last_exc is not None
    raise last_exc


class ProviderRouter:
    """Routes AI requests across Gemini models with validation, backoff, and OpenAI fallback."""

    def __init__(self, settings: Any = None) -> None:
        self.settings = settings

    async def call_with_fallback(
        self,
        *,
        gemini_call: Callable[[str], Awaitable[Any]] | None = None,
        openai_call: Callable[[], Awaitable[Any]] | None = None,
        configured_gemini_model: str | None = None,
        max_retries: int = 2,
        base_delay: float = 0.25,
        max_delay: float = 4.0,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> dict[str, Any]:
        """Try Gemini primary (with model validation + 400/404 fallback + retry),
        then OpenAI fallback if configured, or return a structured failed result.
        Never fabricates a reply when all providers fail.
        """
        errors: list[str] = []
        if configured_gemini_model is None and self.settings is not None:
            configured_gemini_model = getattr(self.settings, "gemini_chat_model", None)

        if gemini_call is not None:
            for model_name in get_gemini_candidate_models(configured_gemini_model):
                try:
                    content = await retry_with_backoff(
                        lambda m=model_name: gemini_call(m),
                        max_retries=max_retries,
                        base_delay=base_delay,
                        max_delay=max_delay,
                        sleep_fn=sleep_fn,
                    )
                    if content is not None and str(content).strip():
                        return make_action_result(
                            status="success",
                            evidence={"provider": "gemini", "model": model_name},
                            provider_reference=model_name,
                            provider="gemini",
                            model=model_name,
                            content=content,
                        )
                    errors.append(f"gemini:{model_name}: empty response")
                except Exception as exc:
                    errors.append(f"gemini:{model_name}: {exc}")
                    if is_model_rejected_error(exc):
                        logger.warning(
                            "Gemini model %s rejected (%s); trying fallback model",
                            model_name,
                            exc,
                        )
                        continue
                    logger.warning("Gemini model %s failed: %s", model_name, exc)

        if openai_call is not None:
            try:
                content = await retry_with_backoff(
                    openai_call,
                    max_retries=max_retries,
                    base_delay=base_delay,
                    max_delay=max_delay,
                    sleep_fn=sleep_fn,
                )
                if content is not None and str(content).strip():
                    return make_action_result(
                        status="success",
                        evidence={"provider": "openai", "model": "openai"},
                        provider_reference="openai",
                        provider="openai",
                        model="openai",
                        content=content,
                    )
                errors.append("openai: empty response")
            except Exception as exc:
                errors.append(f"openai: {exc}")
                logger.warning("OpenAI fallback failed: %s", exc)

        return make_action_result(
            status="failed",
            evidence=None,
            provider_reference=None,
            error="; ".join(errors) if errors else "No AI provider configured",
            message="All AI providers are currently unavailable.",
            provider="none",
            errors=errors,
        )


__all__ = [
    "THIRDHAND_SYSTEM_PROMPT",
    "SYSTEM_PROMPT",
    "LLMRouter",
    "LLMOrchestrator",
    "STATIONS",
    "AIRPORTS",
    "station_code",
    "airport_code",
    "normalize_audio",
    "tool_schemas",
    "KNOWN_GOOD_GEMINI_MODELS",
    "DEFAULT_FALLBACK_GEMINI_MODELS",
    "AIModelRejectedError",
    "AITransientError",
    "is_valid_gemini_model",
    "resolve_gemini_model",
    "get_gemini_candidate_models",
    "is_transient_ai_error",
    "is_model_rejected_error",
    "retry_with_backoff",
    "ProviderRouter",
]
