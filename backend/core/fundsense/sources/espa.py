"""ΕΣΠΑ (espa.gr) — adapter μέσω SearXNG index.

ΓΙΑΤΙ: η λίστα προσκλήσεων (Proclamations.aspx) είναι ASP.NET/JS και δεν
αποδίδει περιεχόμενο ούτε με Playwright render. Όπως στη ΓΓΕΚ, ο **δικός μας
SearXNG** με `site:espa.gr` δίνει φρέσκο index από τα upstream engines:
τα calls έχουν σταθερό URL pattern `ProclamationsFS.aspx?item=NNNN` (και
`GGEAFS.aspx?item=NNN` για καταλόγους παρεχόντων).

Provenance: `raw.via="searxng"` + `raw.item` — καμία σιωπηλή αλλοίωση.
"""
from __future__ import annotations

import html as html_module
import re
from typing import Any

import httpx

SOURCE = "funder_espa"
LABEL = "ΕΣΠΑ 2021–2027"
_SEARX_DEFAULT = "http://127.0.0.1:8888"
_SEARX_QUERIES = (
    "site:espa.gr πρόσκληση",
    "site:espa.gr προκήρυξη",
    "site:espa.gr ProclamationsFS",
    "site:espa.gr δράση χρηματοδότηση",
)
_CALL_RX = re.compile(
    r"/(ProclamationsFS|GGEAFS)\.aspx/?\?item=(\d+)", re.I)
_EXCLUDE = re.compile(
    r"απόσπασ|αποσπασ|μετακίνηση|μετακινηση|προσληψ|θέσεων προσωπικού|"
    r"δελτίο τύπου|δελτιο τυπου", re.I)


def _clean(value: Any) -> str:
    return html_module.unescape(
        re.sub(r"\s+", " ", str(value or ""))).strip()


def _normalize_url(url: str) -> str:
    return str(url).replace(".aspx/?item=", ".aspx?item=").rstrip("/")


def parse_searx_proclamations(
    payload: dict[str, Any], *, limit: int = 60,
) -> list[dict[str, Any]]:
    """Καθαρός parser: SearXNG JSON → μοναδικά ΕΣΠΑ calls (testable)."""
    out: dict[str, dict[str, Any]] = {}
    for row in (payload or {}).get("results") or []:
        url = str(row.get("url") or "")
        match = _CALL_RX.search(url)
        if not match:
            continue
        kind = match.group(1).lower()
        item = match.group(2)
        title = _clean(row.get("title"))
        # Οι τίτλοι συχνά κουβαλούν " - ΕΣΠΑ" suffix από το index
        title = re.sub(r"\s*[-–]\s*ΕΣΠΑ( 2021\s*[-–]\s*2027)?\s*$", "",
                       title).strip()
        if len(title) < 15 or _EXCLUDE.search(title):
            continue
        key = f"{kind}-{item}"
        if key in out:
            continue
        out[key] = {
            "kind": kind,
            "item": item,
            "title": title[:300],
            "link": _normalize_url(url),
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
    parsed = parse_searx_proclamations({"results": rows})
    found: dict[str, dict[str, Any]] = {
        f"{row['kind']}-{row['item']}": row for row in parsed}
    return list(found.values())[: max(1, page_size * max_pages)]


def normalize(raw: dict[str, Any]) -> dict[str, Any] | None:
    title = _clean(raw.get("title"))
    link = _normalize_url(str(raw.get("link") or ""))
    kind = str(raw.get("kind") or "proclamationsfs").lower()
    item = str(raw.get("item") or "").strip()
    match = _CALL_RX.search(link)
    if match:
        kind = match.group(1).lower()
        item = match.group(2)
    if not title or "espa.gr" not in link or not item:
        return None
    if _EXCLUDE.search(title):
        return None
    snippet = _clean(raw.get("snippet"))
    kind_label = ("Κατάλογος παρεχόντων" if kind == "ggeafs"
                  else "Πρόσκληση")
    summary = (f"{kind_label} ΕΣΠΑ (item {item}) — από το ευρετήριο "
               "αναζήτησης site:espa.gr· άνοιξε την επίσημη σελίδα.")
    if snippet:
        summary = f"{snippet[:300]} · {summary}"
    return {
        "source": SOURCE,
        "source_id": f"{kind}-{item}",
        "source_url": link,
        "title": title[:300],
        "summary": summary[:500],
        "instrument_family": "grant",
        "program": LABEL,
        "topic": None,
        "region": "Ελλάδα",
        "country_scope": ["GR"],
        "deadline": None,
        "opens_at": None,
        "budget_eur": None,
        "funding_rate": None,
        "call_status": "forecast",
        "eligibility_rules": [],
        "evidence_required": [],
        "raw": {"via": str(raw.get("via") or "searxng"), "item": item,
                "kind": kind},
    }
