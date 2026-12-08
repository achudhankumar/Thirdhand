"""User privacy controls: structured data export and verified deletion."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from services.audit_logger import delete_user_audit_logs, mask_user_id


def _session_field(session: Any, name: str, default: Any = None) -> Any:
    if session is None:
        return default
    if isinstance(session, dict):
        return session.get(name, default)
    return getattr(session, name, default)


def _serialize_history(history: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for msg in history or []:
        if isinstance(msg, dict):
            items.append(
                {
                    "role": msg.get("role"),
                    "content": msg.get("content"),
                    "created_at": msg.get("created_at"),
                }
            )
        else:
            items.append(
                {
                    "role": getattr(msg, "role", None),
                    "content": getattr(msg, "content", None),
                    "created_at": getattr(msg, "created_at", None),
                }
            )
    return items


async def export_user_data(
    user_id: str,
    memory: Any,
    inbox: Any = None,
) -> dict[str, Any]:
    """Return a clean structured export of a user's session, tasks, reminders, and language."""
    session = await memory.get_session(user_id) if memory is not None else None

    raw_profile = _session_field(session, "profile", {}) or {}
    profile = copy.deepcopy(dict(raw_profile))
    history = _serialize_history(_session_field(session, "history", []))
    booking_obj = _session_field(session, "booking", None)
    if booking_obj is not None and hasattr(booking_obj, "model_dump"):
        booking = booking_obj.model_dump()
    elif isinstance(booking_obj, dict):
        booking = copy.deepcopy(booking_obj)
    else:
        booking = None

    location_obj = _session_field(session, "location", None)
    location = copy.deepcopy(dict(location_obj)) if isinstance(location_obj, dict) else None

    language = profile.get("language")
    tasks = copy.deepcopy(list(profile.get("tasks") or []))
    profile_reminders = copy.deepcopy(list(profile.get("reminders") or []))

    inbox_reminders: list[dict[str, Any]] = []
    if inbox is not None and hasattr(inbox, "reminders"):
        inbox_reminders = list(await inbox.reminders(user_id) or [])

    reminders = [*profile_reminders, *inbox_reminders]

    return {
        "user_id_masked": mask_user_id(user_id),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "language": language,
        "tasks": tasks,
        "reminders": reminders,
        "session": {
            "revision": _session_field(session, "revision", 0),
            "updated_at": _session_field(session, "updated_at", None),
            "expires_at": _session_field(session, "expires_at", None),
            "history_count": len(history),
            "history": history,
            "booking": booking,
            "location": location,
            "profile": profile,
        },
    }


def format_export_summary(export_data: dict[str, Any]) -> str:
    """Format an exported user data dictionary into a concise, readable summary."""
    session = export_data.get("session") or {}
    profile = session.get("profile") or {}
    tasks = export_data.get("tasks") or []
    reminders = export_data.get("reminders") or []
    language = export_data.get("language") or "not set"
    history_count = session.get("history_count", len(session.get("history") or []))

    lines = [
        f"Your Data Export ({export_data.get('user_id_masked', '***')}):",
        f"- Language: {language}",
        f"- Location: {profile.get('place') or profile.get('locality') or 'not set'}",
        f"- Chat history messages: {history_count}",
        f"- Tasks ({len(tasks)}): {', '.join(str(t) for t in tasks[:10]) if tasks else 'none'}",
        f"- Reminders ({len(reminders)}): "
        + (
            ", ".join(str(r.get("title") or r) if isinstance(r, dict) else str(r) for r in reminders[:10])
            if reminders
            else "none"
        ),
        f"- Opted out: {bool(profile.get('opted_out', False))}",
    ]
    return "\n".join(lines)


async def delete_user_data(
    user_id: str,
    memory: Any,
    inbox: Any = None,
    *,
    delete_audit: bool = True,
) -> dict[str, Any]:
    """Delete user session, history, tasks, reminders, and queued inbox items with structured proof."""
    history_count = 0
    tasks_count = 0
    profile_reminders_count = 0
    session_deleted = False

    if memory is not None:
        try:
            session = await memory.get_session(user_id)
            history_count = len(_session_field(session, "history", []) or [])
            profile = _session_field(session, "profile", {}) or {}
            tasks_count = len(profile.get("tasks") or [])
            profile_reminders_count = len(profile.get("reminders") or [])
        except Exception:
            pass
        await memory.delete_session(user_id)
        session_deleted = True

    inbox_deleted = {"inbox": 0, "outbound": 0, "reminders": 0}
    if inbox is not None:
        if hasattr(inbox, "delete_sender_items"):
            result = await inbox.delete_sender_items(user_id)
            if isinstance(result, dict):
                inbox_deleted = {
                    "inbox": int(result.get("inbox", 0)),
                    "outbound": int(result.get("outbound", 0)),
                    "reminders": int(result.get("reminders", 0)),
                }
        elif hasattr(inbox, "cancel_reminders"):
            await inbox.cancel_reminders(user_id)

    audit_deleted = (
        delete_user_audit_logs(user_id)
        if delete_audit
        else {"interactions": 0, "surveys": 0, "unresolved_issues": 0, "awaiting_feedback": 0}
    )

    return {
        "status": "deleted",
        "user_id_masked": mask_user_id(user_id),
        "deleted_at": datetime.now(timezone.utc).isoformat(),
        "session_deleted": session_deleted,
        "history_deleted": history_count,
        "tasks_deleted": tasks_count,
        "reminders_deleted": profile_reminders_count + inbox_deleted["reminders"],
        "inbox_items_deleted": inbox_deleted["inbox"],
        "outbound_items_deleted": inbox_deleted["outbound"],
        "audit_logs_deleted": audit_deleted,
    }
