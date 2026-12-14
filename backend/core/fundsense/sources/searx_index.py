"""Κοινό site-index layer: SearXNG + DDGS με αμοιβαίο fallback.

ΓΙΑΤΙ: τα site: queries μέσω SearXNG εξαρτώνται από τα upstream engines, που
κάνουν rate-limit σε bursts (live: SNF → 0 μετά από πολλά queries). Το **DDGS**
(open source, χωρίς key) δίνει συμπληρωματικά αποτελέσματα. Κάθε query
εκτελείται και στους δύο· merge + dedupe ανά URL.

Καθαρή συνάρτηση `merge_site_results` για tests· οι loaders είναι best-effort
(καμία εξαίρεση δεν διαφεύγει).
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx

_SEARX_DEFAULT = "http://127.0.0.1:8888"


def merge_site_results(
    *groups: list[dict[str, Any]], limit: int = 120,
) -> list[dict[str, Any]]:
    """Merge αποτελεσμάτων (SearXG-style {title,url,content}) με dedupe URL."""
    out: dict[str, dict[str, Any]] = {}
    for group in groups:
        for row in group or []:
            url = str(row.get("url") or "").strip()
            title = str(row.get("title") or "").strip()
            if not url or not title:
                continue
            key = url.casefold()
            if key in out:
                continue
            out[key] = {"title": title[:300], "url": url,
                        "content": str(row.get("content") or "").strip()[:500]}
            if len(out) >= limit:
                return list(out.values())
    return list(out.values())


async def _searx_rows(queries: tuple[str, ...],
                      timeout: float = 40.0) -> list[dict[str, Any]]:
    from backend.config import get_settings

    base = (get_settings().searxng_url or _SEARX_DEFAULT).rstrip("/")
    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=timeout) as client:
        for query in queries:
            try:
                resp = await client.get(f"{base}/search",
                                        params={"q": query,
                                                "format": "json"})
                if resp.status_code != 200:
                    continue
                for row in (resp.json().get("results") or []):
                    rows.append({"title": row.get("title"),
                                 "url": row.get("url"),
                                 "content": row.get("content")})
            except Exception:  # noqa: BLE001 — μία query δεν ρίχνει τις άλλες
                continue
    return rows


async def _ddgs_rows(queries: tuple[str, ...]) -> list[dict[str, Any]]:
    def _run(query: str) -> list[dict[str, Any]]:
        from ddgs import DDGS

        return DDGS().text(query, max_results=25)

    rows: list[dict[str, Any]] = []
    for query in queries:
        try:
            found = await asyncio.to_thread(_run, query)
        except Exception:  # noqa: BLE001 — π.χ. «No results found» του DDGS
            continue
        for row in found or []:
            rows.append({"title": row.get("title"),
                         "url": row.get("href") or row.get("url"),
                         "content": row.get("body") or row.get("snippet")})
    return rows


async def site_search(
    queries: tuple[str, ...], *, limit: int = 120,
) -> list[dict[str, Any]]:
    """SearXNG + DDGS για κάθε query → merged αποτελέσματα (dedupe URL)."""
    searx_task = asyncio.create_task(_searx_rows(queries))
    ddgs_task = asyncio.create_task(_ddgs_rows(queries))
    searx_rows, ddgs_rows = await asyncio.gather(searx_task, ddgs_task,
                                                 return_exceptions=True)
    if isinstance(searx_rows, BaseException):
        searx_rows = []
    if isinstance(ddgs_rows, BaseException):
        ddgs_rows = []
    return merge_site_results(searx_rows, ddgs_rows, limit=limit)
