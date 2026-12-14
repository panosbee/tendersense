"""FundSense — Web search με open-source providers (χωρίς keys).

Σειρά προτεραιότητας:
1. **DDGS** (DuckDuckGo, MIT, χωρίς key) — προεπιλογή.
2. **SearXNG** (self-hosted metasearch) — αν οριστεί `SEARXNG_URL`.
3. **Jina** (`s.jina.ai`) — προαιρετικό, μόνο αν υπάρχει credit.

Κάθε provider είναι απομονωμένος: αποτυχία → επόμενος· αν όλοι αποτύχουν,
επιστρέφεται note με τους λόγους (καμία σιωπηλή αποτυχία). Τα αποτελέσματα
κανονικοποιούνται σε {title, url, snippet}.
"""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from loguru import logger

Rows = list[dict[str, Any]]
Provider = Callable[[str, int], Awaitable[Rows]]


def normalize_ddgs(rows: list[dict[str, Any]]) -> Rows:
    out: Rows = []
    for row in rows or []:
        title = str(row.get("title") or "").strip()
        url = str(row.get("href") or row.get("url") or "").strip()
        snippet = str(row.get("body") or row.get("snippet") or "").strip()
        if title and url:
            out.append({"title": title[:200], "url": url,
                        "snippet": snippet[:400]})
    return out


def normalize_searx(payload: dict[str, Any]) -> Rows:
    out: Rows = []
    for row in (payload or {}).get("results") or []:
        title = str(row.get("title") or "").strip()
        url = str(row.get("url") or "").strip()
        snippet = str(row.get("content") or "").strip()
        if title and url:
            out.append({"title": title[:200], "url": url,
                        "snippet": snippet[:400]})
    return out


async def _ddgs(query: str, top_n: int) -> Rows:
    def _run() -> list[dict[str, Any]]:
        from ddgs import DDGS

        return DDGS().text(query, max_results=top_n)

    return normalize_ddgs(await asyncio.to_thread(_run))


async def _searxng(query: str, top_n: int) -> Rows:
    from backend.config import get_settings
    import httpx

    settings = get_settings()
    if not settings.searxng_url:
        raise RuntimeError("searxng not configured")
    url = settings.searxng_url.rstrip("/") + "/search"
    async with httpx.AsyncClient(timeout=settings.websearch_timeout_sec) as c:
        resp = await c.get(url, params={"q": query, "format": "json",
                                        "safesearch": 1})
        resp.raise_for_status()
    return normalize_searx(resp.json())[:top_n]


async def _jina(query: str, top_n: int) -> Rows:
    from backend.core.jina.client import search_web as jina_search

    results = await asyncio.to_thread(jina_search, query=query,
                                      top_n=top_n, timeout=25)
    out: Rows = []
    for item in results or []:
        title = getattr(item, "title", None)
        url = getattr(item, "url", None)
        snippet = (getattr(item, "description", None)
                   or getattr(item, "content", None))
        if title and url:
            out.append({"title": str(title)[:200], "url": str(url),
                        "snippet": str(snippet or "")[:400]})
    return out


PROVIDERS: tuple[tuple[str, Provider], ...] = (
    ("ddgs", _ddgs),
    ("searxng", _searxng),
)


def _provider_chain() -> tuple[tuple[str, Provider], ...]:
    """Διαβάζει τα globals τη στιγμή της κλήσης (testable με monkeypatch).

    Jina αφαιρέθηκε — άδειο (402), όχι «εσχάτη λύση» με σιωπηλή αποτυχία.
    SearXNG (self-hosted) + DDGS καλύπτουν.
    """
    return (("ddgs", _ddgs), ("searxng", _searxng))


async def search_web(
    query: str, *, top_n: int = 5,
) -> tuple[Rows, str | None]:
    """(rows, note). Δοκιμάζει providers με τη σειρά — ποτέ δεν σκάει."""
    query = (query or "").strip()
    if not query:
        return [], "empty_query"
    failures: list[str] = []
    for name, provider in _provider_chain():
        try:
            rows = await provider(query, top_n)
            if rows:
                note = None if name == "ddgs" else f"provider: {name}"
                return rows[:top_n], note
            failures.append(f"{name}: empty")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{name}: {type(exc).__name__}")
            logger.debug("websearch {} failed: {}", name, exc)
    return [], "web_unavailable: " + "; ".join(failures)
