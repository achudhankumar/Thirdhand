"""Google OAuth 2.0 authorization, HMAC state signing, code exchange, and token refresh."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlencode

import httpx

from services.capabilities import make_action_result

logger = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"
GMAIL_COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"
DEFAULT_GOOGLE_SCOPES = (GOOGLE_CALENDAR_SCOPE, GMAIL_COMPOSE_SCOPE)
_EXPIRY_SKEW_SECONDS = 60


def _secret_value(value: Any) -> str:
    """Safely extract a stripped string from a SecretStr or plain value."""
    if value is None:
        return ""
    if hasattr(value, "get_secret_value"):
        return str(value.get_secret_value() or "").strip()
    return str(value).strip()


def _get_google_oauth_config(settings: Any) -> tuple[str, str, str]:
    """Return (client_id, client_secret, redirect_uri) from settings."""
    client_id = _secret_value(getattr(settings, "google_client_id", ""))
    client_secret = _secret_value(getattr(settings, "google_client_secret", ""))
    redirect_uri = _secret_value(getattr(settings, "google_redirect_uri", ""))
    return client_id, client_secret, redirect_uri


def has_google_oauth_credentials(settings: Any) -> bool:
    """Return True only when both Google OAuth client ID and secret are configured."""
    client_id, client_secret, _ = _get_google_oauth_config(settings)
    return bool(client_id and client_secret)


def _get_signing_key(settings: Any) -> bytes:
    """Return the HMAC key used to sign OAuth state tokens."""
    raw = _secret_value(getattr(settings, "session_hash_key", ""))
    if not raw:
        raise ValueError("SESSION_HASH_KEY is required to sign OAuth state")
    return raw.encode("utf-8")


def sign_oauth_state(
    user_id: str,
    settings: Any,
    *,
    ttl_seconds: int = 600,
) -> str:
    """Create an HMAC-SHA256 signed OAuth state token bound to user_id."""
    clean_user_id = str(user_id or "").strip()
    if not clean_user_id:
        raise ValueError("user_id is required to sign OAuth state")
    key = _get_signing_key(settings)
    payload = {
        "user_id": clean_user_id,
        "nonce": secrets.token_urlsafe(16),
        "exp": int(time.time()) + max(60, int(ttl_seconds)),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).decode("ascii")
    signature = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{signature}"


def verify_oauth_state(state: str, settings: Any) -> dict[str, Any] | None:
    """Verify an HMAC-signed OAuth state token and return its payload, or None."""
    if not state or not isinstance(state, str) or "." not in state:
        return None
    try:
        key = _get_signing_key(settings)
    except ValueError:
        return None

    payload_b64, provided_sig = state.rsplit(".", 1)
    if not payload_b64 or not provided_sig:
        return None

    expected_sig = hmac.new(
        key, payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None

    try:
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, json.JSONDecodeError):
        return None

    if not isinstance(payload, dict):
        return None
    user_id = str(payload.get("user_id") or "").strip()
    exp = payload.get("exp")
    if not user_id or not isinstance(exp, (int, float)):
        return None
    if time.time() > float(exp):
        return None
    return payload


def build_authorization_url(
    user_id: str,
    settings: Any,
    *,
    scopes: Sequence[str] = DEFAULT_GOOGLE_SCOPES,
    redirect_uri: str | None = None,
) -> dict[str, Any]:
    """Build a Google OAuth 2.0 authorization URL with HMAC-signed state."""
    client_id, client_secret, configured_redirect = _get_google_oauth_config(settings)
    if not client_id or not client_secret:
        return make_action_result(
            status="unsupported",
            message="Google OAuth client credentials are not configured.",
            error="missing_google_oauth_credentials",
        )
    resolved_redirect = (redirect_uri or configured_redirect).strip()
    if not resolved_redirect:
        return make_action_result(
            status="unsupported",
            message="Google OAuth redirect URI is not configured.",
            error="missing_google_redirect_uri",
        )

    state = sign_oauth_state(user_id, settings)
    scope_str = " ".join(s.strip() for s in scopes if s and s.strip())
    params = {
        "client_id": client_id,
        "redirect_uri": resolved_redirect,
        "response_type": "code",
        "scope": scope_str,
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
        "state": state,
    }
    auth_url = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"
    return make_action_result(
        status="pending",
        evidence={"auth_url": auth_url, "scopes": scope_str.split()},
        handoff_url=auth_url,
        message="Authorize Google access using the link below.",
        auth_url=auth_url,
        state=state,
    )


async def _post_token_request(
    payload: dict[str, str],
    settings: Any,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """POST form-encoded parameters to Google's OAuth token endpoint."""
    timeout = float(getattr(settings, "http_timeout_seconds", 30.0) or 30.0)
    if http_client is not None:
        response = await http_client.post(GOOGLE_TOKEN_URL, data=payload)
        response.raise_for_status()
        data = response.json()
    else:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(GOOGLE_TOKEN_URL, data=payload)
            response.raise_for_status()
            data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Invalid token response payload")
    return data


async def exchange_code(
    code: str,
    settings: Any,
    *,
    redirect_uri: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Exchange an OAuth authorization code for real Google OAuth tokens."""
    client_id, client_secret, configured_redirect = _get_google_oauth_config(settings)
    if not client_id or not client_secret:
        return make_action_result(
            status="unsupported",
            message="Google OAuth client credentials are not configured.",
            error="missing_google_oauth_credentials",
        )
    resolved_redirect = (redirect_uri or configured_redirect).strip()
    if not resolved_redirect:
        return make_action_result(
            status="unsupported",
            message="Google OAuth redirect URI is not configured.",
            error="missing_google_redirect_uri",
        )
    clean_code = str(code or "").strip()
    if not clean_code:
        return make_action_result(
            status="failed",
            message="Missing authorization code.",
            error="missing_code",
        )

    payload = {
        "code": clean_code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": resolved_redirect,
        "grant_type": "authorization_code",
    }
    try:
        data = await _post_token_request(payload, settings, http_client=http_client)
    except httpx.HTTPStatusError as exc:
        logger.warning("Google token exchange failed with status %s", exc.response.status_code)
        return make_action_result(
            status="failed",
            message="Google OAuth token exchange failed.",
            error=f"http_{exc.response.status_code}",
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Google token exchange error: %s", type(exc).__name__)
        return make_action_result(
            status="failed",
            message="Google OAuth token exchange could not be completed.",
            error=type(exc).__name__,
        )

    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        return make_action_result(
            status="failed",
            message="Google OAuth response did not include an access token.",
            error="missing_access_token",
        )

    now = int(time.time())
    expires_in = int(data.get("expires_in") or 3600)
    tokens = {
        "access_token": access_token,
        "refresh_token": str(data.get("refresh_token") or "").strip(),
        "token_type": str(data.get("token_type") or "Bearer"),
        "scope": str(data.get("scope") or ""),
        "expires_at": now + expires_in,
        "connected_at": now,
    }
    return make_action_result(
        status="success",
        evidence={
            "token_type": tokens["token_type"],
            "scope": tokens["scope"],
            "expires_at": tokens["expires_at"],
            "has_refresh_token": bool(tokens["refresh_token"]),
        },
        message="Google account connected.",
        tokens=tokens,
    )


async def refresh_access_token(
    refresh_token: str,
    settings: Any,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Refresh an expired Google OAuth access token using a refresh token."""
    client_id, client_secret, _ = _get_google_oauth_config(settings)
    if not client_id or not client_secret:
        return make_action_result(
            status="unsupported",
            message="Google OAuth client credentials are not configured.",
            error="missing_google_oauth_credentials",
        )
    clean_refresh = str(refresh_token or "").strip()
    if not clean_refresh:
        return make_action_result(
            status="failed",
            message="No Google refresh token available; please reconnect Google.",
            error="missing_refresh_token",
        )

    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": clean_refresh,
        "grant_type": "refresh_token",
    }
    try:
        data = await _post_token_request(payload, settings, http_client=http_client)
    except httpx.HTTPStatusError as exc:
        logger.warning("Google token refresh failed with status %s", exc.response.status_code)
        return make_action_result(
            status="failed",
            message="Google OAuth token refresh failed.",
            error=f"http_{exc.response.status_code}",
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Google token refresh error: %s", type(exc).__name__)
        return make_action_result(
            status="failed",
            message="Google OAuth token refresh could not be completed.",
            error=type(exc).__name__,
        )

    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        return make_action_result(
            status="failed",
            message="Google OAuth refresh response did not include an access token.",
            error="missing_access_token",
        )

    now = int(time.time())
    expires_in = int(data.get("expires_in") or 3600)
    tokens = {
        "access_token": access_token,
        "refresh_token": str(data.get("refresh_token") or clean_refresh).strip(),
        "token_type": str(data.get("token_type") or "Bearer"),
        "scope": str(data.get("scope") or ""),
        "expires_at": now + expires_in,
    }
    return make_action_result(
        status="success",
        evidence={
            "token_type": tokens["token_type"],
            "expires_at": tokens["expires_at"],
        },
        message="Google access token refreshed.",
        tokens=tokens,
    )


def check_google_connection(
    session_profile: dict[str, Any] | None,
    settings: Any,
) -> dict[str, Any]:
    """Check whether real Google OAuth tokens exist in the user's session profile."""
    if not has_google_oauth_credentials(settings):
        return make_action_result(
            status="unsupported",
            message="Google OAuth client credentials are not configured.",
            error="missing_google_oauth_credentials",
            connected=False,
        )

    token_data = (
        session_profile.get("google_oauth")
        if isinstance(session_profile, dict)
        else None
    )
    if not isinstance(token_data, dict):
        return make_action_result(
            status="failed",
            message="Google account is not connected.",
            error="not_connected",
            connected=False,
        )

    access_token = str(token_data.get("access_token") or "").strip()
    refresh_token = str(token_data.get("refresh_token") or "").strip()
    if not access_token and not refresh_token:
        return make_action_result(
            status="failed",
            message="Google account is not connected.",
            error="not_connected",
            connected=False,
        )

    expires_at = token_data.get("expires_at")
    is_expired = isinstance(expires_at, (int, float)) and time.time() >= (
        float(expires_at) - _EXPIRY_SKEW_SECONDS
    )
    if is_expired and not refresh_token:
        return make_action_result(
            status="failed",
            message="Google OAuth token expired and no refresh token is stored.",
            error="token_expired",
            connected=False,
        )

    return make_action_result(
        status="success",
        evidence={
            "scope": str(token_data.get("scope") or ""),
            "expires_at": expires_at,
            "has_refresh_token": bool(refresh_token),
            "needs_refresh": is_expired,
        },
        message="Google account is connected.",
        connected=True,
    )


async def get_valid_access_token(
    session_profile: dict[str, Any] | None,
    settings: Any,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Return a valid Google access token, refreshing it if expired and possible."""
    status = check_google_connection(session_profile, settings)
    if status["status"] != "success":
        return status

    token_data = session_profile["google_oauth"]  # type: ignore[index]
    access_token = str(token_data.get("access_token") or "").strip()
    refresh_token = str(token_data.get("refresh_token") or "").strip()
    expires_at = token_data.get("expires_at")
    is_expired = not access_token or (
        isinstance(expires_at, (int, float))
        and time.time() >= (float(expires_at) - _EXPIRY_SKEW_SECONDS)
    )
    if not is_expired:
        return make_action_result(
            status="success",
            evidence={"refreshed": False},
            message="Using active Google access token.",
            access_token=access_token,
            refreshed_tokens=None,
        )

    refreshed = await refresh_access_token(
        refresh_token, settings, http_client=http_client
    )
    if refreshed["status"] != "success":
        return refreshed
    new_tokens = refreshed["tokens"]
    return make_action_result(
        status="success",
        evidence={"refreshed": True, "expires_at": new_tokens.get("expires_at")},
        message="Refreshed Google access token.",
        access_token=new_tokens["access_token"],
        refreshed_tokens=new_tokens,
    )
