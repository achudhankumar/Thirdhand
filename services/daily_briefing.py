"""On-request daily briefing combining real Open-Meteo weather, tasks, and due reminders."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from services.global_support.providers import CITY
from services.global_support.regional import fetch_open_meteo_weather
from services.global_support.schedule import DEFAULT_TIMEZONE

_HEADERS = {
    "tamil": {
        "title": "தினசரி சுருக்கம்",
        "weather": "வானிலை",
        "tasks": "பணிகள்",
        "due": "நினைவூட்டல்கள் (இப்போது)",
        "upcoming": "வரவிருக்கும் நினைவூட்டல்கள்",
        "no_tasks": "சேமிக்கப்பட்ட பணிகள் இல்லை.",
        "no_due": "நிலுவையில் நினைவூட்டல்கள் இல்லை.",
        "weather_unavailable": "கிடைக்கவில்லை",
    },
    "tanglish": {
        "title": "Daily Briefing",
        "weather": "Weather",
        "tasks": "Ungal Tasks",
        "due": "Due Reminders",
        "upcoming": "Upcoming Reminders",
        "no_tasks": "Tasks edhuvum save aagala.",
        "no_due": "Due reminders edhuvum illa.",
        "weather_unavailable": "Unavailable",
    },
    "english": {
        "title": "Daily Briefing",
        "weather": "Weather",
        "tasks": "Tasks",
        "due": "Due Reminders",
        "upcoming": "Upcoming Reminders",
        "no_tasks": "No tasks saved.",
        "no_due": "No due reminders.",
        "weather_unavailable": "Unavailable",
    },
}


def _extract_state(session_or_state: Any) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, Any]]]:
    if isinstance(session_or_state, dict):
        profile = session_or_state.get("profile")
        if not isinstance(profile, dict):
            profile = {}
        location = session_or_state.get("location")
        if not isinstance(location, dict):
            location = profile.get("global_location") if isinstance(profile.get("global_location"), dict) else None
        reminders = session_or_state.get("reminders")
        if not isinstance(reminders, list):
            reminders = profile.get("reminders") if isinstance(profile.get("reminders"), list) else []
        return profile, location, list(reminders)

    profile = getattr(session_or_state, "profile", None)
    if not isinstance(profile, dict):
        profile = {}
    location = getattr(session_or_state, "location", None)
    if not isinstance(location, dict):
        location = profile.get("global_location") if isinstance(profile.get("global_location"), dict) else None
    reminders = profile.get("reminders") if isinstance(profile.get("reminders"), list) else []
    return profile, location, list(reminders)


def _resolve_weather_location(profile: dict[str, Any], location: dict[str, Any] | None) -> dict[str, Any] | None:
    loc: dict[str, Any] = {}
    if isinstance(location, dict):
        loc.update(location)
    city = loc.get("city") or profile.get("pending_city") or profile.get("place")
    if isinstance(city, str) and city.strip():
        city_clean = city.strip()
        loc["city"] = city_clean
        row = CITY.get(city_clean.lower())
        if row is not None:
            loc.setdefault("timezone", row[3])
            loc.setdefault("latitude", row[5])
            loc.setdefault("longitude", row[6])
    if "latitude" in loc and "longitude" in loc:
        return loc
    if "city" in loc and str(loc["city"]).lower() in CITY:
        return loc
    return None


def build_daily_briefing(
    session_or_state: Any,
    settings: Any = None,
    now: datetime | None = None,
    enable_open_meteo: bool | None = None,
) -> dict[str, Any]:
    """Build an honest, compact daily briefing from real weather, tasks, and reminders."""
    now_utc = now or datetime.now(timezone.utc)
    now_ts = now_utc.timestamp()
    profile, location, reminders = _extract_state(session_or_state)

    weather_loc = _resolve_weather_location(profile, location)
    tz_name = (
        (weather_loc or {}).get("timezone")
        or (location or {}).get("timezone")
        or DEFAULT_TIMEZONE
    )
    zone = ZoneInfo(str(tz_name))
    local_now = now_utc.astimezone(zone)

    meteo_flag = (
        enable_open_meteo
        if enable_open_meteo is not None
        else getattr(settings, "enable_open_meteo", None)
    )
    weather = fetch_open_meteo_weather(weather_loc, enable_open_meteo=meteo_flag)

    tasks = [str(t) for t in (profile.get("tasks") or []) if str(t).strip()]

    due_reminders: list[dict[str, Any]] = []
    upcoming_reminders: list[dict[str, Any]] = []
    for r in reminders:
        if not isinstance(r, dict) or r.get("status", "pending") != "pending":
            continue
        due_ts = float(r.get("time", 0))
        r_tz = str(r.get("timezone") or tz_name)
        r_local = datetime.fromtimestamp(due_ts, timezone.utc).astimezone(ZoneInfo(r_tz))
        item = {
            "id": r.get("id"),
            "title": str(r.get("title") or ""),
            "due_local": r_local.strftime("%Y-%m-%d %H:%M %Z"),
            "recurrence": r.get("recurrence"),
        }
        if due_ts <= now_ts:
            due_reminders.append(item)
        else:
            upcoming_reminders.append(item)

    lang = str(profile.get("language") or "english").strip().lower()
    labels = _HEADERS.get(lang, _HEADERS["english"])

    lines: list[str] = [
        f"*{labels['title']}* ({local_now:%Y-%m-%d %H:%M %Z})",
        "",
    ]

    if weather.get("status") == "success":
        lines.append(
            f"*{labels['weather']} ({weather['city']}):* {weather['temperature_c']} °C, precip {weather['precipitation_mm']} mm (Open-Meteo)"
        )
    else:
        lines.append(
            f"*{labels['weather']}:* {labels['weather_unavailable']} ({weather.get('reason', 'unavailable')})"
        )

    lines.append(f"*{labels['tasks']}:*")
    if tasks:
        for task in tasks[:10]:
            lines.append(f"• {task}")
    else:
        lines.append(f"• {labels['no_tasks']}")

    lines.append(f"*{labels['due']}:*")
    if due_reminders:
        for item in due_reminders[:10]:
            rec = f" [{item['recurrence']}]" if item.get("recurrence") else ""
            lines.append(f"• {item['title']} ({item['due_local']}){rec}")
    else:
        lines.append(f"• {labels['no_due']}")

    if upcoming_reminders:
        lines.append(f"*{labels['upcoming']}:*")
        for item in upcoming_reminders[:5]:
            rec = f" [{item['recurrence']}]" if item.get("recurrence") else ""
            lines.append(f"• {item['title']} ({item['due_local']}){rec}")

    summary = "\n".join(lines)[:1200]
    return {
        "status": "success",
        "timezone": str(tz_name),
        "generated_at": local_now.isoformat(),
        "weather": weather,
        "tasks": tasks,
        "due_reminders": due_reminders,
        "upcoming_reminders": upcoming_reminders,
        "summary": summary,
        "evidence": {
            "weather_source": weather.get("source") if weather.get("status") == "success" else None,
            "task_count": len(tasks),
            "due_reminder_count": len(due_reminders),
            "upcoming_reminder_count": len(upcoming_reminders),
        },
    }
