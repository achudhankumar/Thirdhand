import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from playwright.async_api import async_playwright

logger = logging.getLogger(__name__)

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
DATA_DIR = Path("data/whatsapp/browser_profiles")

PLATFORM_SEARCH_URLS = {
    "zomato": "https://www.zomato.com/",
    "swiggy": "https://www.swiggy.com/",
    "blinkit": "https://blinkit.com/",
    "zepto": "https://www.zeptonow.com/",
    "amazon": "https://www.amazon.in/",
    "flipkart": "https://www.flipkart.com/",
}


def build_platform_handoff_url(
    platform_id: str, dish_name: str = "", restaurant_name: str = ""
) -> str:
    """Build an official platform search URL for manual user handoff."""
    pid = (platform_id or "").lower()
    query = " ".join(part for part in (dish_name, restaurant_name) if part).strip()
    if pid == "zomato":
        return f"https://www.zomato.com/search?{urlencode({'q': query})}" if query else "https://www.zomato.com/"
    if pid == "swiggy":
        return f"https://www.swiggy.com/search?{urlencode({'query': query})}" if query else "https://www.swiggy.com/"
    if pid == "blinkit":
        return f"https://blinkit.com/s/?{urlencode({'q': query})}" if query else "https://blinkit.com/"
    if pid == "zepto":
        return f"https://www.zeptonow.com/search?{urlencode({'query': query})}" if query else "https://www.zeptonow.com/"
    if pid == "amazon":
        return f"https://www.amazon.in/s?{urlencode({'k': query})}" if query else "https://www.amazon.in/"
    if pid == "flipkart":
        return f"https://www.flipkart.com/search?{urlencode({'q': query})}" if query else "https://www.flipkart.com/"
    return PLATFORM_SEARCH_URLS.get(pid, "https://www.google.com/search?" + urlencode({"q": query or pid}))


class LiveWebBrowserEngine:
    """Manages persistent Chrome browser profiles and honest automation status reporting."""

    @classmethod
    def get_user_profile_dir(cls, user_id: str, platform_id: str) -> Path:
        p_dir = DATA_DIR / f"{user_id}_{platform_id}"
        p_dir.mkdir(parents=True, exist_ok=True)
        return p_dir

    @classmethod
    async def is_platform_authenticated(cls, user_id: str, platform_id: str) -> bool:
        """Check if persistent profile exists and has valid login cookies."""
        p_dir = cls.get_user_profile_dir(user_id, platform_id)
        cookies_file = p_dir / "cookies.json"
        if not cookies_file.exists():
            return False
        try:
            with open(cookies_file, "r", encoding="utf-8") as f:
                cookies = json.load(f)
                return bool(cookies and len(cookies) > 2)
        except Exception:
            return False

    @classmethod
    async def initiate_interactive_login(
        cls, user_id: str, platform_id: str
    ) -> dict[str, Any]:
        """Record pending interactive login handoff URL for user OTP login."""
        p_dir = cls.get_user_profile_dir(user_id, platform_id)
        login_url = PLATFORM_SEARCH_URLS.get(
            (platform_id or "").lower(), "https://www.zomato.com"
        )

        state_file = p_dir / "auth_status.json"
        with open(state_file, "w", encoding="utf-8") as f:
            json.dump(
                {"status": "awaiting_otp", "url": login_url, "user_id": user_id}, f
            )

        return {
            "status": "awaiting_otp",
            "login_url": login_url,
            "instructions": f"Open {platform_id.title()} directly to complete OTP authentication.",
        }

    @classmethod
    async def execute_live_cart_automation(
        cls,
        user_id: str,
        platform_id: str,
        restaurant_name: str,
        dish_name: str,
        city: str = "Tiruchirappalli",
    ) -> dict[str, Any]:
        """Attempt browser automation or honestly report failure/unsupported status.

        Never fabricates fixed prices or 'item_added_to_live_cart' on failure.
        """
        p_dir = cls.get_user_profile_dir(user_id, platform_id)
        handoff_url = build_platform_handoff_url(
            platform_id, dish_name=dish_name, restaurant_name=restaurant_name
        )

        logger.info(
            "Checking live browser cart automation for %s on %s...",
            dish_name,
            platform_id,
        )

        try:
            async with async_playwright() as p:
                context = await p.chromium.launch_persistent_context(
                    user_data_dir=str(p_dir),
                    executable_path=CHROME_PATH,
                    headless=True,
                    args=["--no-sandbox", "--disable-setuid-sandbox"],
                )
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(handoff_url, timeout=15000)
                page_title = await page.title()
                logger.info("Browser reached target: %s", page_title)
                await context.close()
        except Exception as exc:
            logger.warning("Live browser automation failed: %s", exc)
            return {
                "status": "failed",
                "cart_status": "failed",
                "evidence": None,
                "provider_reference": None,
                "error": f"Browser automation failed: {exc}",
                "shop_name": restaurant_name or None,
                "dish_name": dish_name or None,
                "handoff_url": handoff_url,
            }

        return {
            "status": "unsupported",
            "cart_status": "unsupported",
            "evidence": None,
            "provider_reference": None,
            "error": (
                f"Automated live cart addition and price extraction on {platform_id} "
                "are not supported without an authenticated storefront checkout flow."
            ),
            "shop_name": restaurant_name or None,
            "dish_name": dish_name or None,
            "handoff_url": handoff_url,
        }
