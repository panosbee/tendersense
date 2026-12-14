"""InvestSense sources — generic helpers (re-use από FundSense, μηδέν dup)."""
from __future__ import annotations

import hashlib
import html as html_module
import re
from typing import Any

import httpx

from backend.core.fundsense.sources.base import (  # noqa: F401
    content_checksum,
    extract_numbers,
    first,
    now_utc,
    parse_iso_datetime,
)
from backend.core.fundsense.sources.funders import clean_html  # noqa: F401

SIGNAL_TYPES = (
    "ppp", "privatisation", "strategic_investment", "infrastructure",
    "funding_program", "regulation", "ma", "corporate_action",
    "environmental_permit", "other",
)
SIGNAL_STAGES = (
    "announced", "planning", "market_testing", "tender_preparation",
    "tender", "awarded", "closed", "unknown",
)

_TAG_RX = re.compile(r"<[^>]+>")


def render_text(value: Any) -> str:
    """WP REST field ({'rendered': ...}) → καθαρό κείμενο."""
    rendered = value.get("rendered") if isinstance(value, dict) else value
    text = html_module.unescape(str(rendered or ""))
    return re.sub(r"\s+", " ", _TAG_RX.sub(" ", text)).strip()


class WPPostsAdapter:
    """Γενικός adapter για WordPress REST API (`wp-json/wp/v2/posts`).

    Υποκλάσεις: SOURCE, API, SIGNAL_TYPE, AUTHORITY, προαιρετικά FILTER_RX
    (keyword φίλτρο αξίας — αν None, όλα τα posts γίνονται signals).
    """

    SOURCE = ""
    API = ""
    SIGNAL_TYPE = "other"
    AUTHORITY = ""
    FILTER_RX: re.Pattern | None = None
    HEADERS = {"User-Agent": "TenderSenseBot/1.0 (+investsense)"}

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        per_page = min(50, max(1, page_size * max_pages))
        params = {
            "per_page": per_page,
            "orderby": "date",
            "order": "desc",
            "_fields": "id,date,link,title,excerpt",
        }
        async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                     headers=self.HEADERS) as client:
            resp = await client.get(self.API, params=params)
            resp.raise_for_status()
            data = resp.json()
        return data if isinstance(data, list) else []

    def _stage(self, title: str, excerpt: str = "") -> str:
        return "announced"

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        title = render_text(raw.get("title"))
        link = str(raw.get("link") or "").strip()
        if not title or not link:
            return None
        excerpt = clean_html(render_text(raw.get("excerpt")))
        if self.FILTER_RX and not self.FILTER_RX.search(f"{title} {excerpt}"):
            return None
        return {
            "source_id": hashlib.sha1(link.encode("utf-8")).hexdigest()[:20],
            "source_url": link,
            "wp_id": raw.get("id"),
            "title": title[:300],
            "summary": excerpt[:2000] or None,
            "signal_type": self.SIGNAL_TYPE,
            "stage": self._stage(title, excerpt),
            "authority": self.AUTHORITY,
            "budget_eur": None,
            "observed_at": parse_iso_datetime(raw.get("date")),
            "raw": {"page": raw.get("_endpoint") or self.API,
                    "date": raw.get("date")},
        }
