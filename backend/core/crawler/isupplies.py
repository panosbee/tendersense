"""iSupplies portal crawler.

The iSupplies platform (multi-tenant: `<subdomain>.isupplies.gr`) renders the
public list of micro-procurement competitions client-side via a jQuery
plugin called `dataplus`. The actual data endpoint is::

    POST /search_item   (application/x-www-form-urlencoded)

It returns JSON of the form::

    { "count": <int>, "items": [ {<column>: <value>}, ... ], ... }

Each list row carries `competitions.id` which we use to compose the public
detail URL ``/competitions/view/<id>``.

Public guests can read all metadata fields shown in the detail panel
(title, foreas, contact, status, dates, budget, criterion, ALE, year, ΑΑΔ).
PDF attachments and the items table require a free supplier account, so we
record what we can scrape today and keep the auth-gated data for a later
phase.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from loguru import logger
from selectolax.parser import HTMLParser

from backend.config import get_settings
from backend.core.crawler import http
from backend.core.parser.isupplies_html import (
    extract_csrf_token,
    parse_detail_page,
)
from backend.models.tender import Tender, TenderStatus

# ── Constants ───────────────────────────────────────────────────────────────
_LIST_PATH = {
    "active": "/competitions/micro/active",
    "completed": "/competitions/micro/completed",
}
_SEARCH_ENDPOINT = "/search_item"
_DETAIL_PATH = "/competitions/view/{id}"

# dataplus default columns we replicate (we don't really need labels server-side
# but the field MUST be present for Laravel form validation).
_LIST_COLUMNS = {
    "competitions.title": "Title",
    "competitions.order_number": "OrderNumber",
    "competitions.bid_start": "BidStart",
    "competitions.bid_end": "BidEnd",
}
_LIST_SORT_COLUMN = "competitions.order_number"
_LIST_SEARCH_COLUMNS = ["competitions.title", "competitions.order_number"]


@dataclass(slots=True)
class IsuppliesAuthority:
    """Just enough info to crawl a single subdomain."""

    subdomain: str
    official_name: str
    authority_id: str | None = None  # Mongo ObjectId (string) once persisted

    @property
    def base_url(self) -> str:
        return f"https://{self.subdomain}.isupplies.gr"


# ── Helpers ─────────────────────────────────────────────────────────────────
async def _bootstrap_session(base_url: str, listing_kind: str) -> str:
    """Open the public listing page, capture CSRF token and seed cookies.

    Returns the CSRF token. Cookies are kept by the shared httpx client.
    """
    path = _LIST_PATH[listing_kind]
    resp = await http.get(path, base_url=base_url)
    resp.raise_for_status()
    token = extract_csrf_token(resp.text)
    if not token:
        raise RuntimeError(
            f"iSupplies: CSRF token not found on {base_url}{path}"
        )
    return token


def _build_search_form(token: str, page: int, items_per_page: int) -> dict[str, str]:
    form: dict[str, str] = {}
    for col, label in _LIST_COLUMNS.items():
        form[f"check_columns[{col}]"] = label
    for i, col in enumerate(_LIST_SEARCH_COLUMNS):
        form[f"columns[{i}]"] = col
    form.update(
        {
            "table": "active_competitions",
            "competition_type": "micro",
            "column_sort": _LIST_SORT_COLUMN,
            "primary": "competitions.id",
            "term": "",
            "page": str(page),
            "show_mine": "0",
            "sort_type": "desc",
            "items_per_page": str(items_per_page),
            "_token": token,
        }
    )
    return form


_DATE_RE = re.compile(r"^\s*(\d{2})/(\d{2})/(\d{4})\s+(\d{2}):(\d{2})\s*$")


def _parse_isupplies_dt(s: str | None) -> str | None:
    """iSupplies ships ``DD/MM/YYYY HH:MM`` strings — return ISO-8601 (no tz)
    so MongoDB stores them as datetime via Pydantic's str-coercion."""
    if not s:
        return None
    m = _DATE_RE.match(s)
    if not m:
        return None
    d, mo, y, h, mi = m.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:00"


def _list_table_for(kind: str) -> str:
    return "active_competitions" if kind == "active" else "completed_competitions"


# ── Public API ──────────────────────────────────────────────────────────────
async def list_tenders(
    authority: IsuppliesAuthority,
    *,
    listing_kind: str = "active",
    max_pages: int | None = None,
    items_per_page: int | None = None,
) -> list[Tender]:
    """Walk the dataplus pagination of one iSupplies subdomain and return
    Tender records (without detail-page metadata yet)."""
    settings = get_settings()
    if listing_kind not in _LIST_PATH:
        raise ValueError(f"unknown listing_kind: {listing_kind}")
    page_size = items_per_page or settings.crawler_isupplies_page_size
    max_pages_eff = max_pages or settings.crawler_max_pages_per_source

    token = await _bootstrap_session(authority.base_url, listing_kind)
    headers = {
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Referer": authority.base_url + _LIST_PATH[listing_kind],
        "Origin": authority.base_url,
    }

    status_for_kind: TenderStatus = "active" if listing_kind == "active" else "completed"
    table_name = _list_table_for(listing_kind)

    out: list[Tender] = []
    seen_ids: set[str] = set()
    page = 1
    total_count: int | None = None

    while page <= max_pages_eff:
        form = _build_search_form(token, page, page_size)
        form["table"] = table_name
        resp = await http.post(
            _SEARCH_ENDPOINT,
            base_url=authority.base_url,
            data=form,
            headers=headers,
        )
        if resp.status_code != 200:
            logger.warning(
                "iSupplies[{}] search_item HTTP {} on page {}",
                authority.subdomain, resp.status_code, page,
            )
            break

        ctype = resp.headers.get("content-type", "")
        if "application/json" not in ctype:
            logger.warning(
                "iSupplies[{}] non-JSON response on page {} (ctype={!r})",
                authority.subdomain, page, ctype,
            )
            break

        payload: dict[str, Any] = resp.json()
        items: list[dict[str, Any]] = payload.get("items") or []
        if total_count is None:
            try:
                total_count = int(payload.get("count") or 0)
            except (TypeError, ValueError):
                total_count = 0
            logger.info(
                "iSupplies[{}/{}] total tenders reported = {}",
                authority.subdomain, listing_kind, total_count,
            )

        if not items:
            break

        new_in_page = 0
        for it in items:
            cid = it.get("competitions.id")
            if cid is None:
                continue
            sid = str(cid)
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            new_in_page += 1
            tender = Tender(
                source="isupplies",
                source_id=f"isupplies:{authority.subdomain}:{sid}",
                authority_name=authority.official_name,
                authority_subdomain=authority.subdomain,
                title=str(it.get("competitions.title") or "").strip(),
                status=status_for_kind,
                bid_start=_parse_isupplies_dt(it.get("competitions.bid_start")),  # type: ignore[arg-type]
                deadline=_parse_isupplies_dt(it.get("competitions.bid_end")),  # type: ignore[arg-type]
                url=f"{authority.base_url}{_DETAIL_PATH.format(id=sid)}",
                extra_metadata={
                    "order_number": it.get("competitions.order_number"),
                    "competition_id": sid,
                },
            )
            if authority.authority_id:
                # Pydantic accepts string for ObjectId via PyObjectId validator
                tender.authority_id = authority.authority_id  # type: ignore[assignment]
            out.append(tender)

        if new_in_page == 0:
            break
        if total_count is not None and len(seen_ids) >= total_count:
            break
        page += 1

    logger.info(
        "iSupplies[{}/{}] discovered {} tenders across {} page(s)",
        authority.subdomain, listing_kind, len(out), page,
    )
    return out


async def fetch_detail(authority: IsuppliesAuthority, source_id: str) -> dict[str, Any]:
    """Fetch & parse the public detail page for a single competition.

    `source_id` must be the bare iSupplies competition id (the trailing number
    of the URL ``/competitions/view/<id>``)."""
    path = _DETAIL_PATH.format(id=source_id)
    resp = await http.get(path, base_url=authority.base_url)
    if resp.status_code != 200:
        raise RuntimeError(
            f"iSupplies detail HTTP {resp.status_code} for {authority.subdomain}/{source_id}"
        )
    parsed = parse_detail_page(resp.text)
    parsed["url"] = authority.base_url + path
    return parsed


def merge_detail_into_tender(tender: Tender, detail: dict[str, Any]) -> Tender:
    """Apply parsed detail-page fields onto an existing Tender instance."""
    from datetime import datetime

    def _to_dt(val: Any) -> Any:
        if val is None or isinstance(val, datetime):
            return val
        if isinstance(val, str):
            try:
                return datetime.fromisoformat(val.replace("Z", "+00:00"))
            except ValueError:
                return None
        return val

    if d := detail.get("description"):
        # Defense-in-depth: το iSupplies detail συχνά έχει HTML entities
        # («&Gamma;&epsilon;…») — καθάρισε τα ΠΡΙΝ αποθηκευτούν.
        from backend.core.semantic.rules import unescape_text

        tender.description = unescape_text(d)
    if v := detail.get("estimated_value_eur"):
        tender.estimated_value_eur = v
    if pub := _to_dt(detail.get("published_at")):
        tender.published_at = pub
    if bs := _to_dt(detail.get("bid_start")):
        tender.bid_start = bs
    if be := _to_dt(detail.get("deadline")):
        tender.deadline = be

    extras = detail.get("extra_metadata") or {}
    merged = dict(tender.extra_metadata or {})
    merged.update(extras)
    tender.extra_metadata = merged

    tender.detail_fetched = True
    from backend.models.base import utcnow as _utcnow

    tender.last_detail_fetch_at = _utcnow()
    return tender


# Re-export selectolax for unit tests / debugging
__all__ = [
    "IsuppliesAuthority",
    "list_tenders",
    "fetch_detail",
    "merge_detail_into_tender",
    "HTMLParser",
]
