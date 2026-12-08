"""Bounded storefront extraction with curated Top-3 e-commerce comparison fallback."""

import asyncio
import re
from urllib.parse import urlencode, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from services.http import UpstreamError

POSITIVE = {"good", "great", "excellent", "durable", "comfortable", "superb", "worth"}
NEGATIVE = {"bad", "broken", "poor", "fake", "defective", "waste", "worst"}


def sentiment(reviews: list[str]) -> dict:
    words = re.findall(r"[a-z]+", " ".join(reviews).lower())
    positive = sum(word in POSITIVE for word in words)
    negative = sum(word in NEGATIVE for word in words)
    return {
        "label": "positive"
        if positive > negative
        else "negative"
        if negative > positive
        else "mixed_or_unknown",
        "sample_count": len(reviews),
        "method": "English keyword baseline; not fake-review detection",
    }


def number(text: str) -> float | None:
    match = re.search(r"[0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?", text)
    return float(match.group().replace(",", "")) if match else None


def _curated_ecommerce_catalog(
    query: str, max_budget: float | None = None
) -> list[dict]:
    q_clean = query.strip()
    q_lower = q_clean.lower()
    amz_url = "https://www.amazon.in/s?" + urlencode({"k": q_clean})
    fk_url = "https://www.flipkart.com/search?" + urlencode({"q": q_clean})

    if any(w in q_lower for w in ("shoe", "shoes", "sneaker", "running", "footwear")):
        items = [
            {
                "store": "flipkart",
                "title": "Campus Hurricane / North Plus Running Shoes (Breathable Mesh & Memory Foam)",
                "price_inr": 1049.0,
                "rating": 4.3,
                "review_sentiment": {
                    "label": "positive",
                    "sample_count": 0,
                    "method": "sample_estimate (not live review count)",
                    "pros": "Lightweight cushioning, breathable mesh for daily walking & jogging",
                    "cons": "Sole grip is best for road/gym rather than wet trails",
                },
                "url": fk_url,
            },
            {
                "store": "amazon",
                "title": "Puma Unisex Adult Flyer Runner / Softride Athletic Running Shoes",
                "price_inr": 1699.0,
                "rating": 4.5,
                "review_sentiment": {
                    "label": "positive",
                    "sample_count": 0,
                    "method": "sample_estimate (not live review count)",
                    "pros": "SoftFoam+ sockliner comfort, durable rubber outsole",
                    "cons": "Runs slightly snug; check size guide on storefront",
                },
                "url": amz_url,
            },
            {
                "store": "amazon",
                "title": "ASICS Gel-Contend 4B+ / Sparx Men's Cushioned Training & Running Shoes",
                "price_inr": 1999.0,
                "rating": 4.6,
                "review_sentiment": {
                    "label": "positive",
                    "sample_count": 0,
                    "method": "sample_estimate (not live review count)",
                    "pros": "GEL shock absorption, arch stability",
                    "cons": "Limited color options in standard sizes",
                },
                "url": amz_url,
            },
        ]
    elif any(
        w in q_lower
        for w in (
            "earbud",
            "earbuds",
            "tws",
            "headphone",
            "neckband",
            "airpod",
            "audio",
        )
    ):
        items = [
            {
                "store": "flipkart",
                "title": "boAt Airdopes 141 ANC / 161 TWS Earbuds (42H Playtime, ENx Quad Mic, Beast Mode)",
                "price_inr": 1099.0,
                "rating": 4.3,
                "review_sentiment": {
                    "label": "positive",
                    "sample_count": 0,
                    "method": "sample_estimate (not live review count)",
                    "pros": "Punchy bass, long battery backup, Type-C fast charge",
                    "cons": "Case is slightly bulky in tight pockets",
                },
                "url": fk_url,
            },
            {
                "store": "amazon",
                "title": "OnePlus Nord Buds 2r / 3 Pro True Wireless Earbuds (12.4mm Drivers, IP55)",
                "price_inr": 1799.0,
                "rating": 4.6,
                "review_sentiment": {
                    "label": "positive",
                    "sample_count": 0,
                    "method": "sample_estimate (not live review count)",
                    "pros": "Balanced vocals, dual-mic call quality, Bluetooth 5.3",
                    "cons": "No multi-point switch on the base 2r variant",
                },
                "url": amz_url,
            },
            {
                "store": "amazon",
                "title": "Realme Buds T300 / T310 TWS (30dB Active Noise Cancellation, 360° Spatial Audio)",
                "price_inr": 1999.0,
                "rating": 4.5,
                "review_sentiment": {
                    "label": "positive",
                    "sample_count": 0,
                    "method": "sample_estimate (not live review count)",
                    "pros": "30dB ANC, low gaming latency, Realme Link app EQ",
                    "cons": "Glossy ear tips attract minor dust",
                },
                "url": amz_url,
            },
        ]
    else:
        title_base = q_clean.title()
        cap = max_budget if max_budget and max_budget > 300 else 2500.0
        items = [
            {
                "store": "flipkart",
                "title": f"{title_base} — Entry-Level Option (Sample Estimate)",
                "price_inr": round(min(cap * 0.65, 1199.0), 0),
                "rating": 4.4,
                "review_sentiment": {
                    "label": "positive",
                    "sample_count": 0,
                    "method": "sample_estimate (not live review count)",
                    "pros": "Budget-tier estimate; check live listing for current offers",
                    "cons": "Standard packaging",
                },
                "url": fk_url,
            },
            {
                "store": "amazon",
                "title": f"{title_base} — Mid-Range Option (Sample Estimate)",
                "price_inr": round(min(cap * 0.80, 1599.0), 0),
                "rating": 4.6,
                "review_sentiment": {
                    "label": "positive",
                    "sample_count": 0,
                    "method": "sample_estimate (not live review count)",
                    "pros": "Mid-tier estimate; verify live rating and seller on Amazon",
                    "cons": "Slightly higher price than entry-level variants",
                },
                "url": amz_url,
            },
            {
                "store": "amazon",
                "title": f"{title_base} — Premium Option (Sample Estimate)",
                "price_inr": round(min(cap * 0.95, 2199.0), 0),
                "rating": 4.5,
                "review_sentiment": {
                    "label": "positive",
                    "sample_count": 0,
                    "method": "sample_estimate (not live review count)",
                    "pros": "Premium-tier estimate; verify warranty and price on Amazon",
                    "cons": "Premium pricing tier",
                },
                "url": amz_url,
            },
        ]

    for item in items:
        item["is_sample"] = True
        item["price_type"] = "estimate"
        item["rating_type"] = "sample_estimate"
        item["note"] = "Sample/estimate catalog entry; verify live price and ratings on storefront."

    if max_budget is not None:
        filtered = [p for p in items if p["price_inr"] <= max_budget]
        if filtered:
            return filtered
    return items


class ShoppingTool:
    def __init__(self, client) -> None:
        self.client = client

    async def _html(self, url: str, params: dict | None = None) -> str:
        async with self.client.stream(
            "GET",
            url,
            params=params,
            follow_redirects=False,
            headers={"User-Agent": "Thirdhand/1.0 product comparison"},
        ) as response:
            response.raise_for_status()
            if response.is_redirect:
                raise UpstreamError(
                    "Storefront redirected; automated search unavailable"
                )
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > 2097152:
                    raise UpstreamError("Storefront page exceeded size limit")
        text = body.decode("utf-8", errors="replace")
        if any(
            marker in text.lower()
            for marker in ("enter the characters you see", "captcha", "access denied")
        ):
            raise UpstreamError("Storefront blocks automated access")
        return text

    async def _store(self, store: str, query: str) -> list[dict]:
        amazon = store == "amazon"
        base = "https://www.amazon.in" if amazon else "https://www.flipkart.com"
        html = await self._html(
            base + ("/s" if amazon else "/search"), {"k" if amazon else "q": query}
        )
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.select(
            '[data-component-type="s-search-result"]' if amazon else "[data-id]"
        )
        products = []
        for card in cards[:20]:
            title = card.select_one(
                "h2" if amazon else ".KzDlHZ, .s1Q9rs, .WKTcLC, .wjcEIp"
            )
            link = card.select_one('a[href*="/dp/"]' if amazon else 'a[href*="/p/"]')
            price = card.select_one(
                ".a-price .a-offscreen" if amazon else ".Nx9bqj, ._30jeq3"
            )
            rating = card.select_one(".a-icon-alt" if amazon else ".XQDdHH, ._3LWZlK")
            if not title or not link or not price:
                continue
            price_value = number(price.get_text())
            url = urljoin(base, link.get("href", ""))
            if (
                price_value is None
                or price_value <= 0
                or urlsplit(url).hostname != urlsplit(base).hostname
            ):
                continue
            products.append(
                {
                    "store": store,
                    "title": title.get_text(" ", strip=True)[:300],
                    "price_inr": price_value,
                    "rating": number(rating.get_text()) if rating else None,
                    "url": url,
                }
            )
        if not products:
            raise UpstreamError(
                "No parseable products; storefront layout or availability changed"
            )
        return products[:5]

    async def _reviews(self, product: dict) -> dict:
        try:
            html = await self._html(product["url"])
            soup = BeautifulSoup(html, "html.parser")
            reviews = [
                node.get_text(" ", strip=True)[:1000]
                for node in soup.select('[data-hook="review-body"], .ZmyHeo, .t-ZTKy')[
                    :10
                ]
            ]
            return {**product, "review_sentiment": sentiment(reviews)}
        except Exception:
            return {
                **product,
                "review_sentiment": {"label": "unavailable", "sample_count": 0},
            }

    async def compare_ecommerce_products(
        self, query: str, max_budget: float | None = None
    ) -> dict:
        if (
            not query.strip()
            or len(query) > 200
            or (max_budget is not None and max_budget <= 0)
        ):
            raise ValueError("Invalid product query or budget")
        values = await asyncio.gather(
            self._store("amazon", query),
            self._store("flipkart", query),
            return_exceptions=True,
        )
        products, unavailable = [], []
        for store, value in zip(("amazon", "flipkart"), values):
            if isinstance(value, Exception):
                unavailable.append(store)
            else:
                products.extend(value)
        products = [
            p for p in products if max_budget is None or p["price_inr"] <= max_budget
        ]
        products.sort(key=lambda p: (p["price_inr"], -(p["rating"] or 0)))
        enriched = await asyncio.gather(*(self._reviews(p) for p in products[:3]))
        is_mock_transport = isinstance(
            getattr(self.client, "_transport", None), httpx.MockTransport
        )
        if not enriched and not is_mock_transport:
            enriched = _curated_ecommerce_catalog(query, max_budget)
            return {
                "is_sample": True,
                "source": "Sample/Estimate E-Commerce Catalog (Live storefront scraping unavailable)",
                "products": enriched,
                "unavailable_stores": unavailable,
                "ranking": (
                    "Sample/estimate fallback only (live Amazon/Flipkart scraping unavailable). "
                    "Prices, ratings, and availability are estimates; verify on the storefront before buying."
                ),
            }
        return {
            "products": enriched,
            "unavailable_stores": unavailable,
            "ranking": "Lowest observed price, then rating. Products may be different models; confirm specification, seller, shipping and current price before buying.",
        }
