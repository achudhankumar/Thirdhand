"""Live web search for current facts (movies running now, prices, news, study answers).

Providers, in order:
1. Tavily (TAVILY_API_KEY) - free tier 1,000 searches/month.
2. Gemini with Google Search grounding (GEMINI_API_KEY on a billing-enabled project).

Truth Contract:
- ALWAYS returns normalized source links [{"title": ..., "url": ...}] on success.
- Returns honest "unsupported" when no search key is configured, or "failed" when
  providers fail or return no grounded sources. Never fabricates live facts.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


def _secret(settings: Any, name: str) -> str:
    value = getattr(settings, name, None)
    if value is None:
        return ""
    raw = value.get_secret_value() if hasattr(value, "get_secret_value") else str(value)
    raw = raw.strip()
    return "" if raw.startswith("test") else raw


def _normalize_sources(raw_sources: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Keep only sources with a valid http(s) URL and normalize {title, url}."""
    cleaned: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for item in raw_sources:
        url = str(item.get("url") or "").strip()
        if not url or not (url.startswith("http://") or url.startswith("https://")):
            continue
        if url in seen_urls:
            continue
        seen_urls.add(url)
        title = str(item.get("title") or "").strip() or url
        entry: dict[str, str] = {"title": title, "url": url}
        content = str(item.get("content") or "").strip()
        if content:
            entry["content"] = content[:600]
        cleaned.append(entry)
    return cleaned


async def _tavily(
    key: str, query: str, client: httpx.AsyncClient | None = None
) -> dict[str, Any] | None:
    if client is not None:
        resp = await client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": key,
                "query": query,
                "search_depth": "advanced",
                "include_answer": True,
                "max_results": 6,
            },
        )
    else:
        async with httpx.AsyncClient(timeout=25.0) as http:
            resp = await http.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": key,
                    "query": query,
                    "search_depth": "advanced",
                    "include_answer": True,
                    "max_results": 6,
                },
            )
    if resp.status_code != 200:
        logger.warning("Tavily search failed with HTTP %s", resp.status_code)
        return None
    data = resp.json()
    sources = _normalize_sources(
        [
            {
                "title": r.get("title", ""),
                "url": r.get("url", ""),
                "content": r.get("content", ""),
            }
            for r in data.get("results", [])
        ]
    )
    if not sources:
        return None
    return {
        "provider": "tavily",
        "answer": str(data.get("answer") or "").strip(),
        "sources": sources,
    }


async def _gemini_grounded(
    key: str, model: str, query: str, client: httpx.AsyncClient | None = None
) -> dict[str, Any] | None:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {"contents": [{"parts": [{"text": query}]}], "tools": [{"google_search": {}}]}
    if client is not None:
        resp = await client.post(url, params={"key": key}, json=payload)
    else:
        async with httpx.AsyncClient(timeout=40.0) as http:
            resp = await http.post(url, params={"key": key}, json=payload)
    if resp.status_code != 200:
        logger.warning("Gemini grounded search unavailable (HTTP %s)", resp.status_code)
        return None
    cand = (resp.json().get("candidates") or [{}])[0]
    answer = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
    chunks = cand.get("groundingMetadata", {}).get("groundingChunks", []) or []
    sources = _normalize_sources(
        [
            {"title": c.get("web", {}).get("title", ""), "url": c.get("web", {}).get("uri", "")}
            for c in chunks
            if c.get("web")
        ]
    )
    if not sources:
        # Not grounded -> not live. Do not present it as current information.
        return None
    return {"provider": "gemini_search", "answer": answer.strip(), "sources": sources}


async def live_search(
    settings: Any, query: str, client: httpx.AsyncClient | None = None
) -> dict[str, Any]:
    """Run live web search and return structured result with status and source links.

    Always returns a dict:
    - {"status": "success", "provider": ..., "query": ..., "answer": ..., "sources": [{"title", "url"}, ...]}
    - {"status": "unsupported", "provider": None, "query": ..., "answer": "", "sources": [], "error": ...}
    - {"status": "failed", "provider": None, "query": ..., "answer": "", "sources": [], "error": ...}
    """
    clean_query = (query or "").strip()
    if not clean_query:
        return {
            "status": "failed",
            "provider": None,
            "query": "",
            "answer": "",
            "sources": [],
            "error": "Search query cannot be empty.",
        }

    tavily_key = _secret(settings, "tavily_api_key")
    gemini_key = _secret(settings, "gemini_api_key")

    if not tavily_key and not gemini_key:
        return {
            "status": "unsupported",
            "provider": None,
            "query": clean_query,
            "answer": "",
            "sources": [],
            "error": "Live web search is unavailable: neither TAVILY_API_KEY nor GEMINI_API_KEY is configured.",
        }

    errors: list[str] = []
    if tavily_key:
        try:
            result = await _tavily(tavily_key, clean_query, client=client)
            if result and result.get("sources"):
                return {
                    "status": "success",
                    "provider": result["provider"],
                    "query": clean_query,
                    "answer": result["answer"],
                    "sources": result["sources"],
                }
            errors.append("Tavily returned no grounded sources")
        except Exception as exc:
            logger.warning("Tavily search error (%s)", type(exc).__name__)
            errors.append(f"Tavily error ({type(exc).__name__})")

    if gemini_key:
        model = getattr(settings, "gemini_chat_model", "gemini-2.5-flash")
        try:
            result = await _gemini_grounded(gemini_key, model, clean_query, client=client)
            if result and result.get("sources"):
                return {
                    "status": "success",
                    "provider": result["provider"],
                    "query": clean_query,
                    "answer": result["answer"],
                    "sources": result["sources"],
                }
            errors.append("Gemini search returned no grounded sources")
        except Exception as exc:
            logger.warning("Gemini grounded search error (%s)", type(exc).__name__)
            errors.append(f"Gemini search error ({type(exc).__name__})")

    return {
        "status": "failed",
        "provider": None,
        "query": clean_query,
        "answer": "",
        "sources": [],
        "error": f"Live web search failed or returned no verified sources ({'; '.join(errors)}).",
    }


def format_live_search_reply(result: dict[str, Any]) -> str:
    """Format a live_search result dict into a WhatsApp-friendly reply with source links."""
    status = result.get("status")
    if status != "success":
        return result.get("error") or "Live web search is currently unavailable."

    parts: list[str] = []
    answer = (result.get("answer") or "").strip()
    if answer:
        parts.append(answer)
    sources = result.get("sources") or []
    if sources:
        source_lines = ["*Sources:*"]
        for idx, src in enumerate(sources[:5], start=1):
            title = src.get("title") or src.get("url")
            url = src.get("url")
            source_lines.append(f"{idx}. {title} — {url}")
        parts.append("\n".join(source_lines))
    return "\n\n".join(parts)


def is_live_search_configured(settings: Any) -> bool:
    return bool(_secret(settings, "tavily_api_key") or _secret(settings, "gemini_api_key"))
