"""Timezone-aware one-off and recurring reminder scheduling with structured proof."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Kolkata"
VALID_RECURRENCES = {None, "once", "daily", "weekly", "weekdays"}
MAX_REMINDERS = 50


def _resolve_timezone(state: dict[str, Any], entry: dict[str, Any] | None = None) -> str:
    if entry and isinstance(entry.get("timezone"), str) and entry["timezone"].strip():
        return entry["timezone"].strip()
    loc = state.get("location")
    if isinstance(loc, dict) and isinstance(loc.get("timezone"), str) and loc["timezone"].strip():
        return loc["timezone"].strip()
    profile = state.get("profile")
    if isinstance(profile, dict):
        gloc = profile.get("global_location")
        if isinstance(gloc, dict) and isinstance(gloc.get("timezone"), str) and gloc["timezone"].strip():
            return gloc["timezone"].strip()
    return DEFAULT_TIMEZONE


def _resolve_local_instant(local: datetime, zone: ZoneInfo) -> datetime:
    if local.tzinfo is not None:
        raise ValueError("Naive local datetime required")
    candidates = set()
    for fold in (0, 1):
        instant = local.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        if instant.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(instant)
    if len(candidates) != 1:
        raise ValueError("Skipped or repeated local time")
    return candidates.pop()


def parse_relative_reminder_time(
    phrase: str, tz_name: str = DEFAULT_TIMEZONE, now: datetime | None = None
) -> tuple[datetime, datetime] | None:
    """Deterministically parse Tamil/Tanglish/English relative time phrases in local tz."""
    import re

    if not isinstance(phrase, str) or not phrase.strip():
        return None
    lower = phrase.strip().casefold()
    zone = ZoneInfo(tz_name)
    now_utc = now or datetime.now(timezone.utc)
    local_now = now_utc.astimezone(zone)

    day_offset: int | None = None
    if any(tok in lower for tok in ("naalaiku", "நாளை", "tomorrow")):
        day_offset = 1
    elif any(tok in lower for tok in ("inniku", "இன்று", "today")):
        day_offset = 0

    time_match = re.search(r"\b(\d{1,2}):(\d{2})\b", lower)
    hour: int | None = None
    minute: int = 0
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
    elif any(tok in lower for tok in ("kaalai", "morning", "காலை")):
        hour, minute = 8, 0
    elif any(tok in lower for tok in ("saayangaalam", "evening", "மாலை")):
        hour, minute = 18, 0
    elif any(tok in lower for tok in ("iravu", "night", "இரவு")):
        hour, minute = 21, 0

    if day_offset is None and hour is None:
        return None
    if day_offset is None:
        day_offset = 0
    if hour is None:
        hour, minute = 9, 0

    target_date = local_now.date() + timedelta(days=day_offset)
    naive = datetime(target_date.year, target_date.month, target_date.day, hour, minute)
    due_utc = _resolve_local_instant(naive, zone)
    if day_offset == 0 and due_utc <= now_utc:
        target_date = local_now.date() + timedelta(days=1)
        naive = datetime(target_date.year, target_date.month, target_date.day, hour, minute)
        due_utc = _resolve_local_instant(naive, zone)
    return due_utc, due_utc.astimezone(zone)


def _parse_due_input(
    due_at: str | datetime, tz_name: str, now: datetime | None = None
) -> tuple[datetime, datetime]:
    try:
        zone = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown timezone: {tz_name}") from exc

    if isinstance(due_at, datetime):
        if due_at.tzinfo is not None:
            due_utc = due_at.astimezone(timezone.utc)
            return due_utc, due_utc.astimezone(zone)
        due_utc = _resolve_local_instant(due_at, zone)
        return due_utc, due_at.replace(tzinfo=zone)

    if not isinstance(due_at, str) or not due_at.strip():
        raise ValueError("Invalid due_at")
    raw = due_at.strip().replace(" ", "T", 1) if " " in due_at.strip() and "T" not in due_at else due_at.strip()
    try:
        parsed = datetime.fromisoformat(raw)
        if parsed.tzinfo is not None:
            due_utc = parsed.astimezone(timezone.utc)
            return due_utc, due_utc.astimezone(zone)
        due_utc = _resolve_local_instant(parsed, zone)
        return due_utc, parsed.replace(tzinfo=zone)
    except ValueError:
        rel = parse_relative_reminder_time(due_at, tz_name, now=now)
        if rel is not None:
            return rel
        raise


def add_reminder(state: dict[str, Any], text: str, now: datetime | None = None) -> str:
    """Legacy string-returning reminder helper; defaults to Asia/Kolkata (IST) when no city set."""
    tz_name = _resolve_timezone(state)
    now = now or datetime.now(timezone.utc)
    try:
        date, clock, title = text.split(maxsplit=2)
        local = datetime.fromisoformat(date + "T" + clock)
        if local.tzinfo is not None:
            raise ValueError()
        zone = ZoneInfo(tz_name)
        try:
            due = _resolve_local_instant(local, zone)
        except ValueError:
            return "That time is skipped or repeated by a clock change. Choose another local time."
    except ValueError:
        return "Use remind YYYY-MM-DD HH:MM description."
    if not now < due < now + timedelta(hours=23):
        return "Choose a time within the next 23 hours for WhatsApp reminder delivery."
    reminders = state.setdefault("reminders", [])
    if len(reminders) >= 20:
        return "Your reminder list is full."
    reminder_id = f"rem_{uuid.uuid4().hex[:12]}"
    reminders.append(
        {
            "id": reminder_id,
            "time": due.timestamp(),
            "title": title[:200],
            "timezone": tz_name,
            "recurrence": None,
            "status": "pending",
            "provider_reference": f"local-schedule:{reminder_id}",
        }
    )
    return f"Reminder saved for {local:%Y-%m-%d %H:%M} in {tz_name}."


def schedule_reminder(
    state: dict[str, Any],
    title: str,
    due_at: str | datetime | None = None,
    recurrence: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Schedule a one-off or recurring reminder and return structured proof."""
    now = now or datetime.now(timezone.utc)
    tz_name = _resolve_timezone(state)

    norm_recurrence = recurrence.strip().lower() if isinstance(recurrence, str) else recurrence
    if norm_recurrence == "once":
        norm_recurrence = None
    if norm_recurrence not in {None, "daily", "weekly", "weekdays"}:
        return {
            "status": "failed",
            "error": "Recurrence must be one of: once, daily, weekly, weekdays.",
            "evidence": None,
            "provider_reference": None,
        }

    clean_title = (title or "").strip()
    if due_at is None:
        parts = clean_title.split(maxsplit=2)
        if len(parts) < 3:
            return {
                "status": "failed",
                "error": "Use YYYY-MM-DD HH:MM description or provide due_at.",
                "evidence": None,
                "provider_reference": None,
            }
        due_at = f"{parts[0]}T{parts[1]}"
        clean_title = parts[2].strip()

    if not clean_title:
        return {
            "status": "failed",
            "error": "Reminder description cannot be empty.",
            "evidence": None,
            "provider_reference": None,
        }

    try:
        due_utc, local_dt = _parse_due_input(due_at, tz_name, now=now)
    except ValueError as exc:
        msg = str(exc)
        if "Skipped or repeated" in msg:
            msg = "That time is skipped or repeated by a clock change. Choose another local time."
        return {
            "status": "failed",
            "error": msg,
            "evidence": None,
            "provider_reference": None,
        }

    if due_utc <= now:
        return {
            "status": "failed",
            "error": "Reminder time must be in the future.",
            "evidence": None,
            "provider_reference": None,
        }

    reminders = state.setdefault("reminders", [])
    active_count = sum(1 for r in reminders if r.get("status", "pending") == "pending")
    if active_count >= MAX_REMINDERS:
        return {
            "status": "failed",
            "error": "Your reminder list is full.",
            "evidence": None,
            "provider_reference": None,
        }

    reminder_id = f"rem_{uuid.uuid4().hex[:12]}"
    provider_ref = f"local-schedule:{reminder_id}"
    entry = {
        "id": reminder_id,
        "time": due_utc.timestamp(),
        "due_iso": local_dt.isoformat(),
        "title": clean_title[:200],
        "timezone": tz_name,
        "recurrence": norm_recurrence,
        "status": "pending",
        "provider_reference": provider_ref,
    }
    reminders.append(entry)
    rec_label = f" [{norm_recurrence}]" if norm_recurrence else ""
    return {
        "status": "success",
        "reminder": dict(entry),
        "evidence": f"Scheduled '{entry['title']}' for {local_dt:%Y-%m-%d %H:%M} ({tz_name}){rec_label}.",
        "provider_reference": provider_ref,
    }


def list_reminders(
    state: dict[str, Any], include_cancelled: bool = False
) -> dict[str, Any]:
    """List reminders formatted in their configured timezone (default IST)."""
    default_tz = _resolve_timezone(state)
    items: list[dict[str, Any]] = []
    for idx, entry in enumerate(state.get("reminders", []), start=1):
        status = entry.get("status", "pending")
        if not include_cancelled and status == "cancelled":
            continue
        tz_name = _resolve_timezone(state, entry)
        zone = ZoneInfo(tz_name)
        local_dt = datetime.fromtimestamp(float(entry["time"]), timezone.utc).astimezone(zone)
        items.append(
            {
                "index": idx,
                "id": entry.get("id", f"idx_{idx}"),
                "title": entry.get("title", ""),
                "time": float(entry["time"]),
                "due_local": local_dt.strftime("%Y-%m-%d %H:%M %Z"),
                "timezone": tz_name,
                "recurrence": entry.get("recurrence"),
                "status": status,
                "provider_reference": entry.get("provider_reference"),
            }
        )
    return {
        "status": "success",
        "reminders": items,
        "count": len(items),
        "timezone": default_tz,
    }


def _find_reminder(state: dict[str, Any], reminder_id: str) -> dict[str, Any] | None:
    reminders = state.get("reminders", [])
    target = str(reminder_id).strip()
    for entry in reminders:
        if entry.get("id") == target:
            return entry
    if target.isdigit():
        idx = int(target) - 1
        if 0 <= idx < len(reminders):
            return reminders[idx]
    return None


def edit_reminder(
    state: dict[str, Any],
    reminder_id: str,
    title: str | None = None,
    due_at: str | datetime | None = None,
    recurrence: str | None = "__unchanged__",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Edit an existing reminder's title, due time, or recurrence."""
    entry = _find_reminder(state, reminder_id)
    if entry is None or entry.get("status") == "cancelled":
        return {
            "status": "failed",
            "error": "Reminder not found.",
            "evidence": None,
            "provider_reference": None,
        }

    now = now or datetime.now(timezone.utc)
    tz_name = _resolve_timezone(state, entry)

    if title is not None:
        clean_title = title.strip()
        if not clean_title:
            return {
                "status": "failed",
                "error": "Reminder description cannot be empty.",
                "evidence": None,
                "provider_reference": None,
            }
        entry["title"] = clean_title[:200]

    if due_at is not None:
        try:
            due_utc, local_dt = _parse_due_input(due_at, tz_name, now=now)
        except ValueError as exc:
            return {
                "status": "failed",
                "error": str(exc),
                "evidence": None,
                "provider_reference": None,
            }
        if due_utc <= now:
            return {
                "status": "failed",
                "error": "Reminder time must be in the future.",
                "evidence": None,
                "provider_reference": None,
            }
        entry["time"] = due_utc.timestamp()
        entry["due_iso"] = local_dt.isoformat()

    if recurrence != "__unchanged__":
        norm_rec = recurrence.strip().lower() if isinstance(recurrence, str) else recurrence
        if norm_rec == "once":
            norm_rec = None
        if norm_rec not in {None, "daily", "weekly", "weekdays"}:
            return {
                "status": "failed",
                "error": "Recurrence must be one of: once, daily, weekly, weekdays.",
                "evidence": None,
                "provider_reference": None,
            }
        entry["recurrence"] = norm_rec

    entry["timezone"] = tz_name
    provider_ref = entry.get("provider_reference") or f"local-schedule:{entry.get('id', reminder_id)}"
    entry["provider_reference"] = provider_ref
    return {
        "status": "success",
        "reminder": dict(entry),
        "evidence": f"Updated reminder '{entry['title']}'.",
        "provider_reference": provider_ref,
    }


def cancel_reminder(state: dict[str, Any], reminder_id: str) -> dict[str, Any]:
    """Cancel an existing reminder by ID or 1-based index."""
    entry = _find_reminder(state, reminder_id)
    if entry is None or entry.get("status") == "cancelled":
        return {
            "status": "failed",
            "error": "Reminder not found.",
            "evidence": None,
            "provider_reference": None,
        }
    entry["status"] = "cancelled"
    provider_ref = entry.get("provider_reference") or f"local-schedule:{entry.get('id', reminder_id)}"
    return {
        "status": "success",
        "reminder": dict(entry),
        "evidence": f"Cancelled reminder '{entry['title']}'.",
        "provider_reference": provider_ref,
    }


def _next_occurrence(local_dt: datetime, recurrence: str, now_utc: datetime) -> datetime:
    zone = local_dt.tzinfo
    candidate = local_dt
    while True:
        if recurrence == "daily":
            candidate = candidate + timedelta(days=1)
        elif recurrence == "weekly":
            candidate = candidate + timedelta(days=7)
        elif recurrence == "weekdays":
            candidate = candidate + timedelta(days=1)
            while candidate.weekday() >= 5:
                candidate = candidate + timedelta(days=1)
        else:
            break
        # Re-anchor naive wall clock in zone so DST transitions stay at the same local hour.
        naive = candidate.replace(tzinfo=None)
        anchored = naive.replace(tzinfo=zone, fold=0).astimezone(timezone.utc)
        if anchored > now_utc:
            return anchored
    return candidate.astimezone(timezone.utc)


def fire_due_reminders(
    state: dict[str, Any], now: datetime | None = None
) -> list[dict[str, Any]]:
    """Return due pending reminders and advance recurring schedules or mark one-offs fired."""
    now = now or datetime.now(timezone.utc)
    now_ts = now.timestamp()
    fired: list[dict[str, Any]] = []

    for entry in state.get("reminders", []):
        if entry.get("status", "pending") != "pending":
            continue
        if float(entry["time"]) > now_ts:
            continue

        fired_snapshot = dict(entry)
        fired.append(fired_snapshot)
        entry["last_fired_at"] = now_ts

        rec = entry.get("recurrence")
        if rec in {"daily", "weekly", "weekdays"}:
            tz_name = _resolve_timezone(state, entry)
            zone = ZoneInfo(tz_name)
            local_dt = datetime.fromtimestamp(float(entry["time"]), timezone.utc).astimezone(zone)
            next_utc = _next_occurrence(local_dt, rec, now)
            entry["time"] = next_utc.timestamp()
            entry["due_iso"] = next_utc.astimezone(zone).isoformat()
        else:
            entry["status"] = "fired"
            entry["fired_at"] = now_ts

    return fired
