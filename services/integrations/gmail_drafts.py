"""Gmail v1 REST API draft creation using httpx and RFC 2822 base64url encoding."""

from __future__ import annotations

import base64
import logging
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote

import httpx

from services.capabilities import make_action_result

logger = logging.getLogger(__name__)

GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1"


async def create_gmail_draft(
    access_token: str,
    *,
    to: str,
    subject: str,
    body: str,
    cc: str | None = None,
    bcc: str | None = None,
    user_id: str = "me",
    http_client: httpx.AsyncClient | None = None,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Create a Gmail draft via Gmail v1 REST API and return a receipt-backed ActionResult."""
    token = str(access_token or "").strip()
    if not token:
        return make_action_result(
            status="failed",
            message="Google access token is required to create a Gmail draft.",
            error="missing_access_token",
        )

    clean_to = str(to or "").strip()
    clean_subject = str(subject or "").strip()
    clean_body = str(body or "")
    if not clean_to or not clean_subject or not clean_body.strip():
        return make_action_result(
            status="failed",
            message="Gmail draft requires recipient (to), subject, and body.",
            error="invalid_draft_payload",
        )

    msg = EmailMessage()
    msg["To"] = clean_to
    msg["Subject"] = clean_subject
    if cc and cc.strip():
        msg["Cc"] = cc.strip()
    if bcc and bcc.strip():
        msg["Bcc"] = bcc.strip()
    msg.set_content(clean_body)

    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    encoded_user = quote(str(user_id or "me").strip(), safe="")
    url = f"{GMAIL_API_BASE}/users/{encoded_user}/drafts"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    payload = {"message": {"raw": raw_b64}}

    try:
        if http_client is not None:
            response = await http_client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "Gmail create_draft failed with status %s",
            exc.response.status_code,
        )
        return make_action_result(
            status="failed",
            message="Gmail failed to create the draft.",
            error=f"http_{exc.response.status_code}",
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Gmail create_draft error: %s", type(exc).__name__)
        return make_action_result(
            status="failed",
            message="Gmail request could not be completed.",
            error=type(exc).__name__,
        )

    if not isinstance(data, dict):
        return make_action_result(
            status="failed",
            message="Gmail returned an invalid response.",
            error="invalid_response",
        )

    draft_id = str(data.get("id") or "").strip()
    if not draft_id:
        return make_action_result(
            status="failed",
            message="Gmail did not return a draft ID.",
            error="missing_draft_id",
        )

    message_obj = data.get("message")
    message_id = (
        str(message_obj.get("id") or "").strip()
        if isinstance(message_obj, dict)
        else ""
    )
    return make_action_result(
        status="success",
        evidence={
            "draft_id": draft_id,
            "message_id": message_id,
            "to": clean_to,
            "subject": clean_subject,
        },
        provider_reference=draft_id,
        message=f"Created Gmail draft to {clean_to}.",
    )
