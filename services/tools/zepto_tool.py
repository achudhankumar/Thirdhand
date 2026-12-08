"""Zepto Quick-Commerce Family Grocery List & Official App Handoff Workflow."""

import re
from typing import Any
from urllib.parse import urlencode

ZEPTO_OFFICIAL_URL = "https://www.zeptonow.com/"
ZEPTO_APP_URL = "https://play.google.com/store/apps/details?id=com.zeptoconsumerapp"

ZEPTO_CATALOG = {
    "milk": ("Aavin Green Magic Milk (500ml)", 27),
    "பால்": ("Aavin Green Magic Milk (500ml)", 27),
    "bread": ("Modern Daily Fresh White Bread (400g)", 45),
    "பிரெட்": ("Modern Daily Fresh White Bread (400g)", 45),
    "egg": ("Farm Fresh White Eggs (6 pcs)", 48),
    "eggs": ("Farm Fresh White Eggs (6 pcs)", 48),
    "முட்டை": ("Farm Fresh White Eggs (6 pcs)", 48),
    "curd": ("Aavin Fresh Thick Curd (500g)", 35),
    "தயிர்": ("Aavin Fresh Thick Curd (500g)", 35),
    "tomato": ("Country Fresh Tomatoes (1 kg)", 36),
    "தக்காளி": ("Country Fresh Tomatoes (1 kg)", 36),
    "onion": ("Sambar / Red Onions (1 kg)", 42),
    "வெங்காயம்": ("Sambar / Red Onions (1 kg)", 42),
    "potato": ("Fresh Farm Potatoes (1 kg)", 38),
    "உருளைக்கிழங்கு": ("Fresh Farm Potatoes (1 kg)", 38),
    "tea": ("Tata Tea Gold Premium (250g)", 145),
    "டீ": ("Tata Tea Gold Premium (250g)", 145),
    "coffee": ("Bru Instant Coffee (50g)", 95),
    "காபி": ("Bru Instant Coffee (50g)", 95),
    "biscuit": ("Parle-G Gold Biscuits (1 kg)", 90),
    "பிஸ்கட்": ("Parle-G Gold Biscuits (1 kg)", 90),
    "maggi": ("Maggi 2-Minute Masala Noodles (Pack of 4)", 56),
    "மேகி": ("Maggi 2-Minute Masala Noodles (Pack of 4)", 56),
    "oil": ("Fortune Sunlite Sunflower Oil (1L Pouch)", 135),
    "எண்ணெய்": ("Fortune Sunlite Sunflower Oil (1L Pouch)", 135),
    "atta": ("Aashirvaad Shudh Chakki Atta (1 kg)", 58),
    "ஆட்டா": ("Aashirvaad Shudh Chakki Atta (1 kg)", 58),
    "rice": ("Deccan Ponni Raw Rice (1 kg)", 65),
    "அரிசி": ("Deccan Ponni Raw Rice (1 kg)", 65),
}


def parse_zepto_cart_items(text: str) -> list[dict[str, Any]]:
    """Extract grocery items, quantities and estimated reference prices from text."""
    lower = text.lower()
    items = []
    seen = set()

    for key, (display_name, unit_price) in ZEPTO_CATALOG.items():
        if key in lower and display_name not in seen:
            seen.add(display_name)
            qty_match = re.search(
                rf"(\d+)\s*(?:packet|pkt|kg|pack|nos|peices)?\s*{re.escape(key)}", lower
            ) or re.search(rf"{re.escape(key)}\s*(\d+)", lower)
            qty = int(qty_match.group(1)) if qty_match else 1
            qty = min(max(qty, 1), 10)
            items.append(
                {
                    "name": display_name,
                    "unit_price": unit_price,
                    "quantity": qty,
                    "subtotal": unit_price * qty,
                    "price_type": "estimate",
                }
            )

    if not items:
        items = [
            {
                "name": "Aavin Green Magic Milk (500ml)",
                "unit_price": 27,
                "quantity": 2,
                "subtotal": 54,
                "price_type": "estimate",
            },
            {
                "name": "Modern Daily Fresh White Bread (400g)",
                "unit_price": 45,
                "quantity": 1,
                "subtotal": 45,
                "price_type": "estimate",
            },
            {
                "name": "Farm Fresh White Eggs (6 pcs)",
                "unit_price": 48,
                "quantity": 1,
                "subtotal": 48,
                "price_type": "estimate",
            },
        ]
    return items


def _zepto_search_url(items: list[dict[str, Any]]) -> str:
    if not items:
        return ZEPTO_OFFICIAL_URL
    first_item = str(items[0].get("name", "")).split("(")[0].strip()
    if not first_item:
        return ZEPTO_OFFICIAL_URL
    return f"https://www.zeptonow.com/search?{urlencode({'query': first_item})}"


def format_zepto_approval_card(
    items: list[dict[str, Any]], profile: dict[str, Any], lang: str = "tanglish"
) -> dict[str, Any]:
    """Generate a Family Guardian approval request before handing off to Zepto."""
    total = sum(i["subtotal"] for i in items)
    pin = profile.get("pincode", "620018")
    locality = profile.get("locality") or profile.get("place") or "Your Locality"
    handoff_url = _zepto_search_url(items)

    item_lines = []
    for idx, item in enumerate(items, 1):
        item_lines.append(
            f"  {idx}. *{item['name']}* × {item['quantity']} — ~₹{item['subtotal']} _(est.)_"
        )
    items_block = "\n".join(item_lines)

    if lang in {"tamil", "tanglish"}:
        text = (
            f"🛒 *Zepto மளிகைப் பட்டியல் (Family Approval Request)*\n\n"
            f"👨‍👩‍👧 *Family Guardian / Admin Approval:*\n"
            f"குடும்பத்தினர் கீழ்கண்ட பொருட்களை வாங்கக் கேட்டுள்ளனர்:\n\n"
            f"📦 *பொருட்கள் (Items):*\n{items_block}\n\n"
            f"💰 *மதிப்பீட்டுத் தொகை (Estimated Total):* ~₹{total} _(நேரடி விலை Zepto ஆப்பில் மாறுபடலாம்)_\n"
            f"📍 *இடம்:* {locality} (Pincode `{pin}`)\n\n"
            f"ℹ️ *குறிப்பு:* Thirdhand AI-ல் நேரடி Zepto ஆர்டர்/பேமெண்ட் வசதி இல்லை. ஒப்புதலுக்குப் பிறகு அதிகாரப்பூர்வ Zepto லிங்க் வழங்கப்படும்.\n\n"
            f"❓ *இந்தப் பட்டியலுக்கு ஒப்புதல் (Approval) தருகிறீர்களா?*"
        )
    else:
        text = (
            f"🛒 *Zepto Grocery List (Family Guardian Approval Request)*\n\n"
            f"👨‍👩‍👧 *Family Guardian / Admin Approval:*\n"
            f"A family member requested these grocery items:\n\n"
            f"📦 *Requested Items:*\n{items_block}\n\n"
            f"💰 *Estimated Total:* ~₹{total} _(live prices & delivery fees are set by Zepto)_\n"
            f"📍 *Delivery Area:* {locality} (Pincode `{pin}`)\n\n"
            f"ℹ️ *Note:* Thirdhand AI does not place live Zepto orders directly. Approving will provide official Zepto app/site handoff links.\n\n"
            f"❓ *Do you approve this grocery list?*"
        )

    buttons = [
        {"id": "approve_zepto_order", "title": "✅ Approve List"},
        {"id": "reject_zepto_order", "title": "❌ Decline"},
    ]

    return {
        "status": "unsupported",
        "evidence": None,
        "provider_reference": None,
        "handoff_url": handoff_url,
        "reply": text,
        "buttons": buttons,
        "order_data": {
            "items": items,
            "total": total,
            "pincode": pin,
            "locality": locality,
            "status": "pending_approval",
        },
    }


def format_zepto_confirmed_card(
    order_data: dict[str, Any], lang: str = "tanglish"
) -> dict[str, Any]:
    """Return an honest unsupported/handoff response after Guardian approval."""
    items = order_data.get("items") or []
    handoff_url = _zepto_search_url(items)
    locality = order_data.get("locality", "Your Area")

    item_lines = "\n".join(
        f"• *{i.get('name', 'Item')}* × {i.get('quantity', 1)}"
        for i in items
    )
    items_section = f"\n📦 *Approved List:*\n{item_lines}\n" if item_lines else ""

    if lang in {"tamil", "tanglish"}:
        text = (
            f"✅ *குடும்ப ஒப்புதல் பதிவு செய்யப்பட்டது (List Approved — Live Order Unsupported)*\n\n"
            f"⚠️ *முக்கிய தகவல்:* Thirdhand AI-ல் நேரடி Zepto API / பேமெண்ட் இணைப்பு இல்லை. "
            f"எனவே எந்த ஆர்டரும் தானாகப் பதிவு செய்யப்படவில்லை, பணமும் பிடித்தம் செய்யப்படவில்லை.\n"
            f"{items_section}\n"
            f"📍 *பகுதி:* {locality}\n\n"
            f"🔗 *அதிகாரப்பூர்வ Zepto தளத்தில் ஆர்டர் செய்ய (Official Handoff):*\n"
            f"• Web: {handoff_url}\n"
            f"• Official Home: {ZEPTO_OFFICIAL_URL}\n"
            f"• Android App: {ZEPTO_APP_URL}"
        )
    else:
        text = (
            f"✅ *Family List Approved (Live Zepto Checkout Unsupported)*\n\n"
            f"⚠️ *Important:* Thirdhand AI does not have live Zepto API or payment integration. "
            f"No order was placed, no rider was assigned, and no payment was charged.\n"
            f"{items_section}\n"
            f"📍 *Area:* {locality}\n\n"
            f"🔗 *Complete your order on the official Zepto website/app:*\n"
            f"• Search Link: {handoff_url}\n"
            f"• Official Site: {ZEPTO_OFFICIAL_URL}\n"
            f"• Android App: {ZEPTO_APP_URL}"
        )

    buttons = [
        {"id": "Search a good food spot near me", "title": "🍽️ Food Spots"},
        {"id": "Book movie ticket", "title": "🎬 Movies"},
    ]

    return {
        "status": "unsupported",
        "evidence": None,
        "provider_reference": None,
        "handoff_url": handoff_url,
        "official_url": ZEPTO_OFFICIAL_URL,
        "app_url": ZEPTO_APP_URL,
        "reply": text,
        "buttons": buttons,
    }
