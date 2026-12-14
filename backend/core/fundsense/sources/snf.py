"""Ίδρυμα Σταύρος Νιάρχος (SNF) — adapter μέσω SearXNG index.

Το snf.org είναι reachable, αλλά το grants-database είναι JS· το SearXNG
index (site:snf.org) επιστρέφει τις σελίδες προγραμμάτων με σταθερό pattern
`/en/work/grants/grants-database/<slug>`. Κρατάμε ΜΟΝΟ αυτές (index/news/
apply/FAQ εκτός). Provenance: `raw.via="searxng"`.
"""
from __future__ import annotations

import html as html_module
import re
from typing import Any

import httpx

SOURCE = "funder_snf"
LABEL = "Ίδρυμα Σταύρος Νιάρχος (SNF)"
_SEARX_DEFAULT = "http://127.0.0.1:8888"
_SEARX_QUERIES = (
    "site:snf.org grants",
    "site:snf.org grant program",
    "site:snf.org grants-database",
    "Stavros Niarchos Foundation grants-database program",
)
_PROGRAM_RX = re.compile(
    r"/work/grants/grants-database/([a-z0-9][a-z0-9-]{7,})/?$", re.I)
_TITLE_SUFFIX_RX = re.compile(
    r"\s*[-–]\s*Stavros Niarchos Foundation.*$", re.I)


def _clean(value: Any) -> str:
    return html_module.unescape(
        re.sub(r"\s+", " ", str(value or ""))).strip()


def parse_searx_programs(
    payload: dict[str, Any], *, limit: int = 60,
) -> list[dict[str, Any]]:
    """Καθαρός parser: SearXNG JSON → μοναδικά SNF programs (testable)."""
    out: dict[str, dict[str, Any]] = {}
    for row in (payload or {}).get("results") or []:
        url = str(row.get("url") or "").split("?")[0].rstrip("/")
        match = _PROGRAM_RX.search(url)
        if not match:
            continue
        slug = match.group(1).casefold()
        title = _TITLE_SUFFIX_RX.sub("", _clean(row.get("title"))).strip()
        if len(title) < 10:
            continue
        if slug in out:
            continue
        out[slug] = {
            "title": title[:300],
            "link": url,
            "slug": slug,
            "snippet": _clean(row.get("content"))[:400],
            "via": "searxng",
        }
        if len(out) >= limit:
            break
    return list(out.values())


async def fetch(*, page_size: int = 100, max_pages: int = 1,
                **_: Any) -> list[dict[str, Any]]:
    from backend.core.fundsense.sources.searx_index import site_search

    rows = await site_search(_SEARX_QUERIES)
    parsed = parse_searx_programs({"results": rows})
    found: dict[str, dict[str, Any]] = {r["slug"]: r for r in parsed}
    return list(found.values())[: max(1, page_size * max_pages)]


def normalize(raw: dict[str, Any]) -> dict[str, Any] | None:
    title = _clean(raw.get("title"))
    link = str(raw.get("link") or "").rstrip("/")
    match = _PROGRAM_RX.search(link)
    if not title or "snf.org" not in link or not match:
        return None
    slug = match.group(1).casefold()
    snippet = _clean(raw.get("snippet"))
    summary = (f"Πρόγραμμα χρηματοδότησης SNF ({slug}) — από το ευρετήριο "
               "αναζήτησης site:snf.org· άνοιξε την επίσημη σελίδα.")
    if snippet:
        summary = f"{snippet[:300]} · {summary}"
    return {
        "source": SOURCE,
        "source_id": slug,
        "source_url": link,
        "title": title[:300],
        "summary": summary[:500],
        "instrument_family": "grant",
        "program": LABEL,
        "topic": None,
        "region": "Διεθνές",
        "country_scope": [],
        "deadline": None,
        "opens_at": None,
        "budget_eur": None,
        "funding_rate": None,
        "call_status": "forecast",
        "eligibility_rules": [],
        "evidence_required": [],
        "raw": {"via": str(raw.get("via") or "searxng"), "slug": slug},
    }
