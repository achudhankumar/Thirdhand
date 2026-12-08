import asyncio
import logging
from typing import Any
from services.tools.platform_auth_manager import PlatformAuthManager, PLATFORM_CATALOG
from services.tools.serviceability_engine import ServiceabilityEngine

logger = logging.getLogger(__name__)


class AutonomousCommerceAgent:
    """Universal Autonomous E-Commerce Agent.
    
    1. Checks real-time Location Serviceability (Pincode / City dark store & courier coverage).
    2. Checks if platform is authenticated for user.
    3. If NOT authenticated: generates WhatsApp login request.
    4. If authenticated & serviceable: executes autonomous cart operations in the background.
    """

    def __init__(self, auth_manager: PlatformAuthManager | None = None):
        self.auth_manager = auth_manager or PlatformAuthManager()

    async def process_order_request(
        self,
        user_id: str,
        query: str,
        user_region: str = "IN",
        user_lang: str = "tamil",
        user_pincode: str = "",
        user_city: str = "",
        user_locality: str = "",
    ) -> dict[str, Any]:
        """Entry point for shopping, groceries, food, or ticketing automation."""
        platform = self.auth_manager.identify_platform(query, user_region=user_region)
        platform_id = platform["platform_id"]
        platform_name = platform.get("name", "Platform")
        icon = platform.get("icon", "🛒")

        # Step 0: Lazy / Contextual Pincode Request if user location is unknown
        if not user_pincode:
            if user_lang in {"tamil", "tanglish"}:
                pin_msg = (
                    f"📍 *உங்கள் பகுதி பின்கோடு என்ன ப்ரோ?*\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"அருகிலுள்ள உணவகங்கள் & {platform_name} டெலிவரி சேவைகளைக் கண்டறிய உங்கள் 6-இலக்க பின்கோடு (எ.கா: `620018`, `621209`, `600028`) தேவை.\n\n"
                    f"கீழே உள்ள ஏரியாவைத் தேர்ந்தெடுக்கலாம் அல்லது உங்கள் பின்கோடை அனுப்பலாம்:"
                )
            else:
                pin_msg = (
                    f"📍 *What is your area Pincode?*\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"To locate nearby restaurants & verified {platform_name} delivery partners, please enter your 6-digit Pincode (e.g. `620018`, `621209`, `600028`) or tap a location below:"
                )
            return {
                "reply": pin_msg,
                "buttons": [
                    {"id": "620018", "title": "📍 Trichy (620018)"},
                    {"id": "621209", "title": "📍 Perambalur (621209)"},
                    {"id": "600028", "title": "📍 Chennai (600028)"},
                ],
                "platform": platform_id,
            }

        # Step 1: Real-Time Location & Dark Store Serviceability Gate
        svc = ServiceabilityEngine.check_serviceability(
            platform_id=platform_id,
            pincode=user_pincode,
            city=user_city,
            locality=user_locality,
            country_code=user_region,
        )

        if not svc.get("is_serviceable"):
            # Inform user that this platform is not operational in their exact location
            alt_name = svc.get("suggested_alternative") or "Amazon / Flipkart"
            alt_pid = svc.get("alternative_platform_id") or "amazon"
            pin_display = f" `{user_pincode}`" if user_pincode else ""

            if user_lang in {"tamil", "tanglish"}:
                unavail_msg = (
                    f"⚠️ *மன்னிக்கவும் ப்ரோ! உங்கள் பகுதியில் {platform_name} சேவை இல்லை*\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"📍 *உங்கள் பகுதி / பின்கோடு:* {user_city or user_locality or 'உங்கள் ஏரியா'}{pin_display}\n"
                    f"❌ *நிலை:* {svc.get('reason')}\n\n"
                    f"💡 *நம்ம AI மாற்று யோசனை (Best Alternative):*\n"
                    f"👉 *{alt_name}* உங்கள் பின்கோடுக்கு வழக்கமாக டெலிவரி செய்கிறது!\n\n"
                    f"நாம் மாற்று தளமான {alt_name}-ல் இந்த ஆர்டரைத் தொடரலாமா?"
                )
            else:
                unavail_msg = (
                    f"⚠️ *Sorry! {platform_name} is not available in your location*\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"📍 *Your Location / Pincode:* {user_city or user_locality or 'Area'}{pin_display}\n"
                    f"❌ *Status:* {svc.get('reason')}\n\n"
                    f"💡 *Recommended Alternative:*\n"
                    f"👉 *{alt_name}* services your postal zone reliably.\n\n"
                    f"Would you like to switch and order via {alt_name}?"
                )

            buttons = [
                {"id": f"Order with {alt_pid}", "title": f"📦 Switch to {alt_pid.title()}"[:20]},
                {"id": "change pincode", "title": "📍 Change Pincode"},
                {"id": "btn_clear_chat", "title": "🧹 Clear Chat"},
            ]
            return {
                "reply": unavail_msg,
                "buttons": buttons,
                "platform_id": platform_id,
                "status": "unserviceable_location",
            }

        # Step 2: Check authentication state
        is_auth = self.auth_manager.is_logged_in(user_id, platform_id)

        if not is_auth:
            # Generate seamless WhatsApp Login Prompt with verified serviceability badge
            login_prompt = self.auth_manager.build_login_prompt(
                user_id=user_id,
                platform_meta=platform,
                user_lang=user_lang,
                original_query=query,
            )
            # Add serviceability confirmation header
            verified_badge = (
                f"✅ *டெலிவரி லொகேஷன் உறுதி செய்யப்பட்டது: {svc.get('eta', 'Active')}*\n\n"
                if user_lang in {"tamil", "tanglish"}
                else f"✅ *Delivery Confirmed to your area: {svc.get('eta', 'Active')}*\n\n"
            )
            login_prompt["reply"] = verified_badge + login_prompt["reply"]
            return login_prompt

        # Step 3: User is authenticated & location is confirmed serviceable:
        # Execute autonomous cart operations in the background
        session_data = self.auth_manager.get_session(user_id, platform_id) or {}
        return await self._execute_cart_automation(
            user_id=user_id,
            platform=platform,
            query=query,
            session_data=session_data,
            user_lang=user_lang,
            eta=svc.get("eta", "10–15 Mins"),
        )

    async def _execute_cart_automation(
        self,
        user_id: str,
        platform: dict[str, Any],
        query: str,
        session_data: dict[str, Any],
        user_lang: str,
        eta: str = "",
    ) -> dict[str, Any]:
        """Attempt live cart automation and honestly report unsupported/failed status."""
        from services.tools.live_web_browser_engine import (
            LiveWebBrowserEngine,
            build_platform_handoff_url,
        )

        platform_id = platform.get("platform_id", "zomato")
        platform_name = platform.get("name", "Store")
        icon = platform.get("icon", "🛒")

        items_detected = self._extract_items_from_query(query)
        primary_dish = items_detected[0]["name"] if items_detected else query.strip()

        chosen_shop = ""
        if any(w in query.casefold() for w in ("kannappa", "கண்ணப்பா")):
            chosen_shop = "Kannappa Chettinad Restaurant"
        elif any(w in query.casefold() for w in ("hyderabad", "ஹைதராபாத்")):
            chosen_shop = "SS Hyderabad Biryani"

        live_res = await LiveWebBrowserEngine.execute_live_cart_automation(
            user_id=user_id,
            platform_id=platform_id,
            restaurant_name=chosen_shop,
            dish_name=primary_dish,
        )

        status = live_res.get("status")
        if status not in {"failed", "unsupported"}:
            status = "unsupported"
        error_detail = live_res.get("error") or (
            f"Automated live cart checkout is not supported on {platform_name}."
        )
        handoff_url = live_res.get("handoff_url") or build_platform_handoff_url(
            platform_id, dish_name=primary_dish, restaurant_name=chosen_shop
        )

        items_list = "\n".join(
            f"• *{i['name']}* × {i['qty']}" for i in items_detected
        )

        if user_lang in {"tamil", "tanglish"}:
            body = (
                f"{icon} *{platform_name} — நேரடி கார்ட் தானியங்கி சேவை இல்லை ({status.title()})*\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"⚠️ *நிலை:* {platform_name} ஆப்பில் தானாக கார்ட் சேர்க்கவோ அல்லது ஆர்டர் செய்யவோ தற்போதைய ஒருங்கிணைப்பில் ஆதரவு இல்லை.\n"
                f"📝 *விவரம்:* {error_detail}\n\n"
                f"🍲 *நீங்கள் கேட்ட பொருட்கள்:*\n{items_list}\n\n"
                f"🔗 *அதிகாரப்பூர்வ {platform_name} தளத்தில் தேட / ஆர்டர் செய்ய:*\n"
                f"{handoff_url}"
            )
        else:
            body = (
                f"{icon} *{platform_name} — Live Cart Automation {status.title()}*\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"⚠️ *Status:* Thirdhand AI cannot automatically add items to a live {platform_name} cart or place orders.\n"
                f"📝 *Details:* {error_detail}\n\n"
                f"🍲 *Requested Items:*\n{items_list}\n\n"
                f"🔗 *Open Official {platform_name} Search:*\n"
                f"{handoff_url}"
            )

        buttons = [
            {"id": "Search a good food spot near me", "title": "🍽️ Food Spots"},
            {"id": "btn_clear_chat", "title": "🧹 Clear Chat"},
        ]

        return {
            "reply": body,
            "buttons": buttons,
            "platform_id": platform_id,
            "status": status,
            "evidence": None,
            "provider_reference": None,
            "error": error_detail,
            "handoff_url": handoff_url,
        }

    def _extract_items_from_query(self, query: str) -> list[dict[str, Any]]:
        """Identify products and food dishes mentioned in message (without fabricated prices)."""
        q = query.casefold()
        items = []

        # Food Dishes (Zomato / Swiggy / Restaurants)
        if any(w in q for w in ("chicken biryani", "சிக்கன் பிரியாணி", "mutton biryani", "மட்டன் பிரியாணி", "biryani", "பிரியாணி")):
            dish_name = "Mutton Biryani" if any(w in q for w in ("mutton", "மட்டன்")) else "Chicken Biryani"
            items.append({"name": dish_name, "qty": 1})
        if any(w in q for w in ("parotta", "பரோட்டா", "porotta", "salna")):
            items.append({"name": "Parotta & Salna", "qty": 1})
        if any(w in q for w in ("fried rice", "ப்ரைட் ரைஸ்", "noodles", "நூடுல்ஸ்")):
            items.append({"name": "Fried Rice / Noodles", "qty": 1})
        if any(w in q for w in ("pizza", "பீட்சா", "burger", "பர்கர்")):
            items.append({"name": "Pizza / Burger", "qty": 1})
        if any(w in q for w in ("dosa", "தோசை", "idli", "இட்லி")):
            items.append({"name": "Dosa / Idli", "qty": 1})
        if any(w in q for w in ("coffee", "காபி", "tea", "டீ")):
            items.append({"name": "Filter Coffee / Tea", "qty": 1})

        # Groceries & Quick-Commerce
        if any(w in q for w in ("milk", "பால்", "paal", "nandini", "amul")):
            items.append({"name": "Milk (1L)", "qty": 1})
        if any(w in q for w in ("bread", "பிரெட்")):
            items.append({"name": "Bread", "qty": 1})
        if any(w in q for w in ("egg", "முட்டை")):
            items.append({"name": "Eggs", "qty": 1})
        if any(w in q for w in ("curd", "தயிர")):
            items.append({"name": "Curd", "qty": 1})
        if any(w in q for w in ("chips", "snack", "lays", "குர்குரே")):
            items.append({"name": "Potato Chips / Snacks", "qty": 1})

        # Electronics & Apparel
        if any(w in q for w in ("earbuds", "headphone", "boat", "oneplus")):
            items.append({"name": "Wireless Earbuds", "qty": 1})
        if any(w in q for w in ("shoe", "shoes", "running")):
            items.append({"name": "Running Sports Shoes", "qty": 1})

        if not items:
            import re
            clean_q = re.sub(
                r"(?i)\b(order|podu|pannu|zomato|swiggy|blinkit|zepto|amazon|flipkart|please|ஒரு|எனக்கு|வந்து|போடு|பண்ணு|சொமேட்டோ|சொமேட்டோல|ஸ்விக்கி|ஸ்விக்கியில)\b",
                "",
                query,
            ).strip()
            items.append({"name": clean_q.title() if clean_q and len(clean_q) >= 3 else "Requested Item", "qty": 1})

        return items
