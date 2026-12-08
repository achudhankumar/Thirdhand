"""Movie Ticket Booking Handoff (Honest Unsupported Status + Official Booking Links)."""

from __future__ import annotations

import urllib.parse
from typing import Any


def is_movie_booking_trigger(text: str) -> bool:
    lower = text.strip().casefold()
    if lower.startswith(
        ("movie_th_", "movie_mv_", "movie_tm_", "movie_st_", "movie_cf_")
    ):
        return True
    triggers = (
        "book movie",
        "book a movie",
        "movie ticket",
        "movie tickets",
        "help me book movie",
        "cinema ticket",
        "cine movie",
        "scene movie",
        "சினிமா டிக்கெட்",
        "படம் டிக்கெட்",
        "padam ticket",
    )
    return any(t in lower for t in triggers)


def _official_booking_links(profile: dict[str, Any]) -> dict[str, str]:
    iso = str(profile.get("global_location", {}).get("country_iso") or "IN").upper()
    city = str(profile.get("place") or profile.get("locality") or "chennai").strip()
    city_slug = "tiruchirappalli" if "trichy" in city.lower() else urllib.parse.quote_plus(city.lower().replace(" ", "-"))

    if iso == "CA":
        return {
            "cineplex": f"https://www.cineplex.com/showtimes?location={urllib.parse.quote_plus(city)}",
            "landmark": "https://www.landmarkcinemas.com/",
        }
    if iso == "US":
        return {
            "fandango": f"https://www.fandango.com/search?q={urllib.parse.quote_plus(city)}",
            "amc": "https://www.amctheatres.com/",
        }
    if iso == "GB":
        return {
            "odeon": "https://www.odeon.co.uk/",
            "vue": "https://www.myvue.com/",
        }
    return {
        "bookmyshow": f"https://in.bookmyshow.com/explore/movies-{city_slug}",
        "ticketnew": "https://www.ticketnew.com/",
        "district": "https://www.district.in/movies/",
    }


async def handle_movie_wizard_step(
    session: Any, user_id: str, text: str, memory: Any
) -> dict[str, Any] | None:
    """Return an honest unsupported/handoff response with official movie booking links."""
    profile = dict(session.profile or {})
    if not profile.get("pincode") and session.location is None:
        return None

    had_wizard = "movie_wizard" in profile
    if not had_wizard and not is_movie_booking_trigger(text):
        return None

    if had_wizard:
        profile.pop("movie_wizard", None)
        await memory.update_profile(user_id, profile)
        if not is_movie_booking_trigger(text):
            return None

    lang = str(profile.get("language") or "english").lower()
    city = str(profile.get("place") or profile.get("locality") or "your city").strip()
    links = _official_booking_links(profile)
    links_block = "\n".join(
        f"• *{name.title()}:* {url}" for name, url in links.items()
    )

    if lang == "tamil":
        body = (
            f"🎬 *சினிமா டிக்கெட் முன்பதிவு (நேரடி முன்பதிவு வசதி இல்லை)*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"⚠️ Thirdhand AI-ல் நேரடி தியேட்டர் / BookMyShow API இணைப்பு இல்லை. "
            f"அதனால் நேரடி காட்சி நேரங்கள், காலி சீட்கள், அல்லது சீட் லாக் (Seat Lock) செய்ய முடியாது.\n\n"
            f"📍 *{city} நகரத்தில் ஓடும் படங்கள் & டிக்கெட் முன்பதிவுக்கு அதிகாரப்பூர்வ தளங்களைப் பயன்படுத்தவும்:*\n"
            f"{links_block}"
        )
    elif lang == "tanglish":
        body = (
            f"🎬 *Movie Ticket Booking (Live Booking Unsupported)*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"⚠️ Thirdhand AI-la live theatre / BookMyShow API integration illa bro. "
            f"Adhanaala real-time showtimes, seat availability paakavo, illa seats lock / checkout pannavo mudiyadhu.\n\n"
            f"📍 *{city}-la running movies & real tickets book panna official booking sites use pannunga:*\n"
            f"{links_block}"
        )
    else:
        body = (
            f"🎬 *Movie Ticket Booking (Live Booking Unsupported)*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"⚠️ Thirdhand AI does not have a live cinema or ticketing API integration, "
            f"so it cannot check real-time showtimes, lock seats, or process ticket checkout.\n\n"
            f"📍 *Book real tickets for {city} on official platforms:*\n"
            f"{links_block}"
        )

    buttons = [
        {"id": "Search a good food spot near me", "title": "🍽️ Food Spots"},
        {"id": "12606 train enga iruku?", "title": "🚆 Train Info"},
    ]
    return {
        "status": "unsupported",
        "evidence": None,
        "provider_reference": None,
        "handoff_urls": links,
        "text": body,
        "buttons": buttons,
    }
