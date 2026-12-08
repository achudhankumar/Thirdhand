"""Google Calendar v3 REST API integration using httpx."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from services.capabilities import make_action_result

logger = logging.getLogger(__name__)

GOOGLE_CALENDAR_API_BASE = "https://www.googleapis.com/calendar/v3"


async def create_calendar_event(
    access_token: str,
    *,
    summary: str,
    start_time: str,
    end_time: str,
    description: str = "",
    location: str = "",
    timezone: str = "UTC",
    calendar_id: str = "primary",
    attendees: list[str] | None = None,
    http_client: httpx.AsyncClient | None = None,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Create a Google Calendar event and return a receipt-backed ActionResult."""
    token = str(access_token or "").strip()
    if not token:
        return make_action_result(
            status="failed",
            message="Google access token is required to create a calendar event.",
            error="missing_access_token",
        )

    clean_summary = str(summary or "").strip()
    clean_start = str(start_time or "").strip()
    clean_end = str(end_time or "").strip()
    if not clean_summary or not clean_start or not clean_end:
        return make_action_result(
            status="failed",
            message="Calendar event requires summary, start_time, and end_time.",
            error="invalid_event_payload",
        )

    payload: dict[str, Any] = {
        "summary": clean_summary,
        "start": {"dateTime": clean_start, "timeZone": timezone or "UTC"},
        "end": {"dateTime": clean_end, "timeZone": timezone or "UTC"},
    }
    if description:
        payload["description"] = description
    if location:
        payload["location"] = location
    if attendees:
        cleaned_attendees = [
            {"email": email.strip()} for email in attendees if email and email.strip()
        ]
        if cleaned_attendees:
            payload["attendees"] = cleaned_attendees

    encoded_calendar_id = quote(str(calendar_id or "primary").strip(), safe="")
    url = f"{GOOGLE_CALENDAR_API_BASE}/calendars/{encoded_calendar_id}/events"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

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
            "Google Calendar create_event failed with status %s",
            exc.response.status_code,
        )
        return make_action_result(
            status="failed",
            message="Google Calendar failed to create the event.",
            error=f"http_{exc.response.status_code}",
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Google Calendar create_event error: %s", type(exc).__name__)
        return make_action_result(
            status="failed",
            message="Google Calendar request could not be completed.",
            error=type(exc).__name__,
        )

    if not isinstance(data, dict):
        return make_action_result(
            status="failed",
            message="Google Calendar returned an invalid response.",
            error="invalid_response",
        )

    event_id = str(data.get("id") or "").strip()
    if not event_id:
        return make_action_result(
            status="failed",
            message="Google Calendar did not return an event ID.",
            error="missing_event_id",
        )

    html_link = str(data.get("htmlLink") or "").strip() or None
    return make_action_result(
        status="success",
        evidence={
            "event_id": event_id,
            "summary": str(data.get("summary") or clean_summary),
            "status": str(data.get("status") or ""),
            "html_link": html_link,
            "start": data.get("start"),
            "end": data.get("end"),
        },
        provider_reference=event_id,
        handoff_url=html_link,
        message=f"Created Google Calendar event '{data.get('summary') or clean_summary}'.",
    )


async def list_calendar_events(
    access_token: str,
    *,
    time_min: str | None = None,
    time_max: str | None = None,
    max_results: int = 10,
    calendar_id: str = "primary",
    http_client: httpx.AsyncClient | None = None,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """List upcoming Google Calendar events via the Calendar v3 REST API."""
    token = str(access_token or "").strip()
    if not token:
        return make_action_result(
            status="failed",
            message="Google access token is required to list calendar events.",
            error="missing_access_token",
        )

    encoded_calendar_id = quote(str(calendar_id or "primary").strip(), safe="")
    url = f"{GOOGLE_CALENDAR_API_BASE}/calendars/{encoded_calendar_id}/events"
    params: dict[str, Any] = {
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": max(1, min(int(max_results), 50)),
    }
    if time_min:
        params["timeMin"] = time_min.strip()
    if time_max:
        params["timeMax"] = time_max.strip()
    headers = {"Authorization": f"Bearer {token}"}

    try:
        if http_client is not None:
            response = await http_client.get(url, params=params, headers=headers)
            response.raise_for_status()
            data = response.json()
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                response = await client.get(url, params=params, headers=headers)
                response.raise_for_status()
                data = response.json()
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "Google Calendar list_events failed with status %s",
            exc.response.status_code,
        )
        return make_action_result(
            status="failed",
            message="Google Calendar failed to list events.",
            error=f"http_{exc.response.status_code}",
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Google Calendar list_events error: %s", type(exc).__name__)
        return make_action_result(
            status="failed",
            message="Google Calendar request could not be completed.",
            error=type(exc).__name__,
        )

    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return make_action_result(
            status="failed",
            message="Google Calendar returned an invalid event list response.",
            error="invalid_response",
        )

    events = [
        {
            "id": str(item.get("id") or ""),
            "summary": str(item.get("summary") or "(No title)"),
            "start": item.get("start"),
            "end": item.get("end"),
            "status": str(item.get("status") or ""),
            "html_link": str(item.get("htmlLink") or ""),
        }
        for item in data["items"]
        if isinstance(item, dict)
    ]
    return make_action_result(
        status="success",
        evidence={"count": len(events), "events": events},
        message=f"Found {len(events)} Google Calendar event(s).",
    )
