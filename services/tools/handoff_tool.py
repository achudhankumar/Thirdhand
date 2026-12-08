"""Safe action handoff & UPI payment request builder.

Truth Contract:
- Never claims an external action or payment was completed.
- Action handoffs always return `executed=False` with an official deep link + prepared summary.
- UPI payment requests (`upi://pay?...`) are ALWAYS explicitly labelled
  "unpaid until you complete it".
"""

from __future__ import annotations

import math
import re
from typing import Any
from urllib.parse import quote, urlencode

_UPI_VPA_RE = re.compile(r"^[a-zA-Z0-9.\-_]{2,256}@[a-zA-Z0-9]{2,64}$")


def is_valid_upi_vpa(vpa: str) -> bool:
    return bool(_UPI_VPA_RE.match((vpa or "").strip()))


def create_upi_payment_request(
    payee_vpa: str,
    payee_name: str,
    amount: float,
    note: str = "Payment",
    currency: str = "INR",
    transaction_ref: str = "",
) -> dict[str, Any]:
    """Build a standard `upi://pay?...` request link labelled 'unpaid until you complete it'."""
    vpa = (payee_vpa or "").strip()
    name = (payee_name or "").strip()
    curr = (currency or "INR").strip().upper()
    txn_note = (note or "Payment").strip()[:80]

    if not is_valid_upi_vpa(vpa):
        return {
            "status": "failed",
            "executed": False,
            "error": "Invalid UPI ID (expected format: name@bank).",
        }
    if not name:
        return {
            "status": "failed",
            "executed": False,
            "error": "Payee name is required for UPI payment request.",
        }
    if not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
        return {
            "status": "failed",
            "executed": False,
            "error": "Amount must be a positive number greater than 0.",
        }
    if curr != "INR":
        return {
            "status": "unsupported",
            "executed": False,
            "error": "UPI payment requests only support INR (cu=INR).",
        }

    amt_str = f"{float(amount):.2f}"
    params: dict[str, str] = {
        "pa": vpa,
        "pn": name,
        "am": amt_str,
        "cu": "INR",
        "tn": txn_note,
    }
    if transaction_ref.strip():
        params["tr"] = transaction_ref.strip()[:35]

    upi_link = f"upi://pay?{urlencode(params, quote_via=quote)}"
    return {
        "status": "handoff_required",
        "executed": False,
        "payment_status": "unpaid",
        "status_label": "unpaid until you complete it",
        "upi_link": upi_link,
        "payee_vpa": vpa,
        "payee_name": name,
        "amount": round(float(amount), 2),
        "currency": "INR",
        "note": txn_note,
        "prepared_summary": (
            f"UPI Payment Request: ₹{amt_str} to {name} ({vpa}) for '{txn_note}' — "
            "unpaid until you complete it."
        ),
        "disclaimer": (
            "This payment is unpaid until you complete it in your UPI app "
            "(Google Pay, PhonePe, Paytm, or BHIM)."
        ),
    }


def create_action_handoff(
    action_type: str,
    summary: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a safe official deep-link handoff with a prepared summary (never claims done)."""
    kind = (action_type or "").strip().lower()
    data = params or {}
    clean_summary = (summary or "").strip() or f"Prepared {kind} handoff"

    official_url = ""
    if kind == "whatsapp_message":
        phone = re.sub(r"\D", "", str(data.get("phone") or ""))
        text = str(data.get("text") or clean_summary)
        official_url = (
            f"https://wa.me/{phone}?{urlencode({'text': text}, quote_via=quote)}"
            if phone
            else f"https://wa.me/?{urlencode({'text': text}, quote_via=quote)}"
        )
    elif kind == "email":
        to = str(data.get("to") or "").strip()
        subject = str(data.get("subject") or "Message")
        body = str(data.get("body") or clean_summary)
        official_url = (
            f"mailto:{quote(to)}?{urlencode({'subject': subject, 'body': body}, quote_via=quote)}"
        )
    elif kind == "maps_directions":
        dest = str(data.get("destination") or data.get("query") or "").strip()
        if not dest:
            return {"status": "failed", "executed": False, "error": "Destination is required."}
        official_url = (
            "https://www.google.com/maps/dir/?"
            + urlencode({"api": "1", "destination": dest}, quote_via=quote)
        )
    elif kind == "maps_search":
        query = str(data.get("query") or "").strip()
        if not query:
            return {"status": "failed", "executed": False, "error": "Map search query is required."}
        official_url = (
            "https://www.google.com/maps/search/?"
            + urlencode({"api": "1", "query": query}, quote_via=quote)
        )
    elif kind == "tneb_pay":
        official_url = "https://www.tnebnet.org/awp/login"
    elif kind == "irctc_book":
        official_url = "https://www.irctc.co.in/nget/train-search"
    elif kind == "bookmyshow":
        official_url = "https://in.bookmyshow.com/"
    elif kind == "youtube_search":
        query = str(data.get("query") or "").strip()
        official_url = (
            "https://www.youtube.com/results?"
            + urlencode({"search_query": query}, quote_via=quote)
        )
    elif kind == "phone_call":
        phone = re.sub(r"[^\d+]", "", str(data.get("phone") or ""))
        if not phone:
            return {"status": "failed", "executed": False, "error": "Phone number is required."}
        official_url = f"tel:{phone}"
    else:
        return {
            "status": "unsupported",
            "executed": False,
            "error": f"Unsupported handoff action type: {action_type}",
        }

    return {
        "status": "handoff_required",
        "executed": False,
        "action_type": kind,
        "official_url": official_url,
        "prepared_summary": clean_summary,
        "note": "Action not executed automatically. Tap the official link to review and complete it yourself.",
    }
