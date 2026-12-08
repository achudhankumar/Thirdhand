import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

AUDIT_DIR = Path("data/whatsapp")
AUDIT_FILE = AUDIT_DIR / "audit_log.json"
REPORT_FILE = AUDIT_DIR / "audit_report.md"

REDACTED_TEXT = "[REDACTED]"


def _ensure_dir() -> None:
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)


def mask_user_id(user_id: str) -> str:
    """Return a non-identifying masked representation of a user ID / phone number."""
    raw = str(user_id or "").strip()
    if not raw:
        return "***"
    if len(raw) <= 4:
        return "***"
    return f"***{raw[-4:]}"


def _hash_value(value: str | None) -> str | None:
    """Return a short deterministic SHA-256 digest for correlation without storing PII."""
    if value is None:
        return None
    text = str(value)
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _mask_text(value: str | None) -> tuple[str | None, str | None, int]:
    """Return (masked_placeholder, sha256_prefix, char_length) for sensitive text."""
    if value is None:
        return None, None, 0
    text = str(value)
    return REDACTED_TEXT, _hash_value(text), len(text)


def _parse_iso_timestamp(ts: Any) -> datetime | None:
    if not isinstance(ts, str) or not ts.strip():
        return None
    try:
        parsed = datetime.fromisoformat(ts.strip())
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _load_data() -> dict[str, Any]:
    _ensure_dir()
    if not AUDIT_FILE.exists():
        return {
            "interactions": [],
            "surveys": [],
            "unresolved_issues": [],
            "awaiting_feedback": {},
        }
    try:
        data = json.loads(AUDIT_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid audit log root structure")
        data.setdefault("interactions", [])
        data.setdefault("surveys", [])
        data.setdefault("unresolved_issues", [])
        data.setdefault("awaiting_feedback", {})
        return data
    except Exception as exc:
        logger.warning("Could not read audit log (%s), initializing empty", exc)
        return {
            "interactions": [],
            "surveys": [],
            "unresolved_issues": [],
            "awaiting_feedback": {},
        }


def _save_data(data: dict[str, Any]) -> None:
    _ensure_dir()
    AUDIT_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _matches_user(entry: dict[str, Any], user_id: str, user_hash: str | None) -> bool:
    raw = str(user_id)
    if user_hash and entry.get("user_hash") == user_hash:
        return True
    return entry.get("user_id") == raw


def log_interaction(
    user_id: str,
    input_type: str,
    user_query: str,
    bot_reply: str,
    is_voice: bool = False,
    raw_transcript: str | None = None,
) -> dict:
    data = _load_data()
    now_iso = datetime.now(timezone.utc).isoformat()
    user_hash = _hash_value(str(user_id))
    masked_uid = mask_user_id(user_id)

    masked_query, query_hash, query_len = _mask_text(user_query)
    masked_reply, reply_hash, reply_len = _mask_text(bot_reply)
    transcript_input = raw_transcript if raw_transcript is not None else (user_query if is_voice else None)
    masked_transcript, transcript_hash, transcript_len = _mask_text(transcript_input)

    record = {
        "id": f"int_{len(data['interactions']) + 1}_{int(datetime.now(timezone.utc).timestamp())}",
        "user_id": masked_uid,
        "user_hash": user_hash,
        "timestamp": now_iso,
        "input_type": input_type,
        "is_voice": bool(is_voice),
        "retention_policy": "ephemeral_privacy_aware",
        "raw_transcript": masked_transcript,
        "transcript_hash": transcript_hash,
        "transcript_length": transcript_len,
        "user_query": masked_query,
        "user_query_hash": query_hash,
        "user_query_length": query_len,
        "bot_reply": masked_reply,
        "bot_reply_hash": reply_hash,
        "bot_reply_length": reply_len,
    }
    data["interactions"].append(record)
    # keep last 2000 interactions
    if len(data["interactions"]) > 2000:
        data["interactions"] = data["interactions"][-2000:]
    _save_data(data)
    return record


def set_awaiting_feedback(user_id: str, awaiting: bool = True) -> None:
    data = _load_data()
    user_hash = _hash_value(str(user_id)) or str(user_id)
    if awaiting:
        user_ints = [i for i in data["interactions"] if _matches_user(i, user_id, user_hash)]
        last_int_id = user_ints[-1]["id"] if user_ints else None
        data["awaiting_feedback"][user_hash] = {
            "interaction_id": last_int_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        # Clean up any legacy raw key if present
        data["awaiting_feedback"].pop(str(user_id), None)
    else:
        data["awaiting_feedback"].pop(user_hash, None)
        data["awaiting_feedback"].pop(str(user_id), None)
    _save_data(data)


def is_awaiting_feedback(user_id: str) -> bool:
    data = _load_data()
    user_hash = _hash_value(str(user_id)) or str(user_id)
    awaiting = data.get("awaiting_feedback", {})
    return user_hash in awaiting or str(user_id) in awaiting


def clear_awaiting_feedback(user_id: str) -> None:
    set_awaiting_feedback(user_id, False)


def record_survey(user_id: str, satisfied: bool) -> dict:
    data = _load_data()
    now_iso = datetime.now(timezone.utc).isoformat()
    user_hash = _hash_value(str(user_id))
    user_ints = [i for i in data["interactions"] if _matches_user(i, user_id, user_hash)]
    last_int = user_ints[-1] if user_ints else None

    is_voice = bool(last_int.get("is_voice", False)) if last_int else False
    survey_entry = {
        "user_id": mask_user_id(user_id),
        "user_hash": user_hash,
        "timestamp": now_iso,
        "satisfied": bool(satisfied),
        "interaction_id": last_int["id"] if last_int else None,
        "user_query": REDACTED_TEXT if last_int else "",
        "user_query_hash": last_int.get("user_query_hash") if last_int else None,
        "is_voice": is_voice,
        "raw_transcript": REDACTED_TEXT if is_voice else None,
        "transcript_hash": last_int.get("transcript_hash") if last_int else None,
    }
    data["surveys"].append(survey_entry)
    _save_data(data)

    if not satisfied:
        set_awaiting_feedback(user_id, awaiting=True)
    else:
        set_awaiting_feedback(user_id, awaiting=False)
    return survey_entry


def record_feedback_explanation(user_id: str, explanation: str) -> dict:
    data = _load_data()
    now_iso = datetime.now(timezone.utc).isoformat()
    user_hash = _hash_value(str(user_id)) or str(user_id)
    awaiting = data.get("awaiting_feedback", {})
    awaiting_info = awaiting.get(user_hash) or awaiting.get(str(user_id)) or {}
    int_id = awaiting_info.get("interaction_id")

    # Locate interaction
    target_int = None
    for item in reversed(data["interactions"]):
        if item["id"] == int_id:
            target_int = item
            break
    if not target_int:
        user_ints = [i for i in data["interactions"] if _matches_user(i, user_id, user_hash)]
        target_int = user_ints[-1] if user_ints else {}

    masked_complaint, complaint_hash, complaint_len = _mask_text(explanation)
    is_voice = bool(target_int.get("is_voice", False))
    issue = {
        "user_id": mask_user_id(user_id),
        "user_hash": user_hash,
        "timestamp": now_iso,
        "user_query": REDACTED_TEXT if target_int else "Unknown",
        "user_query_hash": target_int.get("user_query_hash"),
        "is_voice": is_voice,
        "raw_transcript": REDACTED_TEXT if is_voice else None,
        "transcript_hash": target_int.get("transcript_hash"),
        "bot_reply": REDACTED_TEXT if target_int else "",
        "bot_reply_hash": target_int.get("bot_reply_hash"),
        "user_complaint": masked_complaint,
        "complaint_hash": complaint_hash,
        "complaint_length": complaint_len,
    }
    data["unresolved_issues"].append(issue)
    if "awaiting_feedback" in data:
        data["awaiting_feedback"].pop(user_hash, None)
        data["awaiting_feedback"].pop(str(user_id), None)
    _save_data(data)
    return issue


def prune_old_logs(retention_days: int = 14, now: datetime | None = None) -> dict[str, int]:
    """Remove audit records older than retention_days."""
    data = _load_data()
    reference = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
    cutoff = reference - timedelta(days=max(0, int(retention_days)))

    def _keep(ts_value: Any) -> bool:
        parsed = _parse_iso_timestamp(ts_value)
        if parsed is None:
            return False
        return parsed >= cutoff

    orig_int = len(data["interactions"])
    orig_sur = len(data["surveys"])
    orig_iss = len(data["unresolved_issues"])
    orig_aw = len(data["awaiting_feedback"])

    data["interactions"] = [i for i in data["interactions"] if _keep(i.get("timestamp"))]
    data["surveys"] = [s for s in data["surveys"] if _keep(s.get("timestamp"))]
    data["unresolved_issues"] = [u for u in data["unresolved_issues"] if _keep(u.get("timestamp"))]
    data["awaiting_feedback"] = {
        k: v
        for k, v in data["awaiting_feedback"].items()
        if isinstance(v, dict) and _keep(v.get("timestamp"))
    }

    removed = {
        "interactions": orig_int - len(data["interactions"]),
        "surveys": orig_sur - len(data["surveys"]),
        "unresolved_issues": orig_iss - len(data["unresolved_issues"]),
        "awaiting_feedback": orig_aw - len(data["awaiting_feedback"]),
    }
    if any(removed.values()):
        _save_data(data)
    return removed


def delete_user_audit_logs(user_id: str) -> dict[str, int]:
    """Delete all audit log entries associated with a specific user_id."""
    data = _load_data()
    user_hash = _hash_value(str(user_id))

    orig_int = len(data["interactions"])
    orig_sur = len(data["surveys"])
    orig_iss = len(data["unresolved_issues"])
    orig_aw = len(data["awaiting_feedback"])

    data["interactions"] = [
        i for i in data["interactions"] if not _matches_user(i, user_id, user_hash)
    ]
    data["surveys"] = [
        s for s in data["surveys"] if not _matches_user(s, user_id, user_hash)
    ]
    data["unresolved_issues"] = [
        u for u in data["unresolved_issues"] if not _matches_user(u, user_id, user_hash)
    ]
    if user_hash:
        data["awaiting_feedback"].pop(user_hash, None)
    data["awaiting_feedback"].pop(str(user_id), None)

    removed = {
        "interactions": orig_int - len(data["interactions"]),
        "surveys": orig_sur - len(data["surveys"]),
        "unresolved_issues": orig_iss - len(data["unresolved_issues"]),
        "awaiting_feedback": orig_aw - len(data["awaiting_feedback"]),
    }
    if any(removed.values()):
        _save_data(data)
    return removed


def generate_diagnostic_report() -> str:
    data = _load_data()
    interactions = data.get("interactions", [])
    surveys = data.get("surveys", [])
    issues = data.get("unresolved_issues", [])

    total_queries = len(interactions)
    unique_users = len({i.get("user_hash") or i.get("user_id") for i in interactions})
    voice_notes = len([i for i in interactions if i.get("is_voice")])

    pos_surveys = len([s for s in surveys if s.get("satisfied") is True])
    neg_surveys = len([s for s in surveys if s.get("satisfied") is False])
    total_surveys = pos_surveys + neg_surveys
    satisfaction_rate = (
        f"{(pos_surveys / total_surveys * 100):.1f}%" if total_surveys > 0 else "N/A"
    )

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines = [
        "# 📊 Thirdhand AI - Multi-User Quality & Diagnostic Report",
        f"*Generated on: {now_str}*",
        "",
        "### 📈 Summary Metrics",
        f"- **Active Users:** {unique_users}",
        f"- **Total Interactions:** {total_queries}",
        f"- **Voice Notes (STT):** {voice_notes}",
        f"- **Survey Responses:** {total_surveys} (👍 {pos_surveys} Yes | 👎 {neg_surveys} No)",
        f"- **User Satisfaction Rate:** {satisfaction_rate}",
        f"- **Recorded Unresolved Issues:** {len(issues)}",
        "",
    ]

    if issues:
        lines.append("### ⚠️ Recorded Gaps & Unresolved Issues")
        lines.append("| Time | User | Voice? | Query Hash | Complaint Length |")
        lines.append("|---|---|---|---|---|")
        for iss in issues[-20:]:
            is_v = "🎙️ Voice" if iss.get("is_voice") else "💬 Text"
            q_hash = iss.get("transcript_hash") or iss.get("user_query_hash") or "n/a"
            c_len = iss.get("complaint_length", 0)
            uid = mask_user_id(iss.get("user_id", ""))
            time_short = str(iss.get("timestamp", ""))[:19].replace("T", " ")
            lines.append(f"| {time_short} | {uid} | {is_v} | {q_hash} | {c_len} chars |")
        lines.append("")
    else:
        lines.append("### ⚠️ Recorded Gaps & Unresolved Issues")
        lines.append("*No complaints or negative survey responses recorded yet. Everything running smoothly!*")
        lines.append("")

    if voice_notes > 0:
        lines.append("### 🎙️ Recent Voice Note Metadata")
        lines.append("| Time | User | Transcript Hash | Transcript Length | Reply Length |")
        lines.append("|---|---|---|---|---|")
        recent_voices = [i for i in interactions if i.get("is_voice")][-10:]
        for v in recent_voices:
            t_hash = v.get("transcript_hash") or "n/a"
            t_len = v.get("transcript_length", 0)
            r_len = v.get("bot_reply_length", 0)
            uid = mask_user_id(v.get("user_id", ""))
            time_short = str(v.get("timestamp", ""))[:19].replace("T", " ")
            lines.append(f"| {time_short} | {uid} | {t_hash} | {t_len} chars | {r_len} chars |")
        lines.append("")

    report_content = "\n".join(lines)
    _ensure_dir()
    REPORT_FILE.write_text(report_content, encoding="utf-8")
    return report_content
