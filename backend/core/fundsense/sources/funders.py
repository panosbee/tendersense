"""FundSense — Funder feeds (RSS, χωρίς keys, deterministic).

Οι «μικρές» πηγές του blueprint (ιδρύματα/κοινωφελή) εκθέτουν RSS/HTML.
Εδώ: ένας adapter **ανά feed** (registry `FUNDER_ADAPTERS`) με κοινό parser
stdlib (καμία εξωτερική εξάρτηση). Κρατάμε ΜΟΝΟ καταχωρήσεις που μοιάζουν με
πρόσκληση/πρόγραμμα/υποτροφία — τα υπόλοιπα είναι ενημέρωση, όχι ευκαιρία.

Κάθε item: `call_status="forecast"` (ανακοίνωση χωρίς ρητή προθεσμία — ποτέ
δεν επινοούμε deadline), με σύνδεσμο στην αρχική ανακοίνωση.
"""
from __future__ import annotations

import hashlib
import html as html_module
import re
import xml.etree.ElementTree as ET
from typing import Any

import httpx

from backend.core.fundsense.sources.base import now_utc

_CALL_RX = re.compile(
    r"προκηρ|πρόσκλ|προσκλ|προκήρυξη|υποτροφ|πρόγραμμα|προγράμμα|"
    r"χρηματοδότη|επιχορήγηση|grant|call\s+for|fellowship|funding",
    re.I,
)
_TAG_RX = re.compile(r"<[^>]+>")


class FunderRSSAdapter:
    """RSS/Atom adapter για ένα funder feed."""

    TARGET = "fs_opportunities"

    def __init__(self, key: str, label: str, feed: str,
                 homepage: str | None = None) -> None:
        self.SOURCE = key
        self.label = label
        self.feed = feed
        self.homepage = homepage or feed

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(
                timeout=30, follow_redirects=True,
                headers={"User-Agent": "TenderSenseBot/1.0 (+fundsense)"}
        ) as client:
            resp = await client.get(self.feed)
            resp.raise_for_status()
        return parse_feed(resp.text)[: max(1, page_size * max_pages)]

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        title = html_module.unescape(str(raw.get("title") or "")).strip()
        link = str(raw.get("link") or "").strip()
        if not title or not link:
            return None
        description = clean_html(raw.get("description"))
        if not _CALL_RX.search(f"{title} {description}"):
            return None
        source_id = hashlib.sha1(link.encode("utf-8")).hexdigest()[:20]
        return {
            "source": self.SOURCE,
            "source_id": source_id,
            "source_url": link,
            "title": title[:300],
            "summary": description[:2000] or None,
            "instrument_family": "grant",
            "program": self.label,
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
            "raw": {
                "feed": self.feed,
                "pub_date": raw.get("pub_date"),
                "kind": "funder_announcement",
                "first_seen_at": now_utc().isoformat(),
            },
        }


def clean_html(value: Any) -> str:
    text = html_module.unescape(str(value or ""))
    text = _TAG_RX.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_feed(xml_text: str) -> list[dict[str, Any]]:
    """Καθαρός parser RSS 2.0 / Atom με stdlib (testable)."""
    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    def _text(node: ET.Element, names: tuple[str, ...]) -> str | None:
        for name in names:
            found = node.find(name)
            if found is None:
                found = node.find(f"{{*}}{name}")
            if found is not None:
                if found.text:
                    return found.text
                href = found.get("href")
                if href:
                    return href
        return None

    nodes = root.iter("item")
    for node in nodes:
        items.append({
            "title": _text(node, ("title",)),
            "link": _text(node, ("link", "guid")),
            "description": _text(node, ("description", "summary",
                                        "content")),
            "pub_date": _text(node, ("pubDate", "published", "updated")),
        })
    if items:
        return items

    for node in root.iter("{http://www.w3.org/2005/Atom}entry"):
        items.append({
            "title": _text(node, ("title",)),
            "link": _text(node, ("link",)),
            "description": _text(node, ("summary", "content")),
            "pub_date": _text(node, ("published", "updated")),
        })
    return items


_GRANT_LINK_RX = re.compile(r"/(ell|gr|en)/grants/", re.I)
_ANCHOR_RX = re.compile(
    r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)


def parse_grants_html(html_text: str, base_url: str) -> list[dict[str, Any]]:
    """Καθαρός parser: σελίδα «grants» → μοναδικά call-like links (testable)."""
    from urllib.parse import urljoin

    out: dict[str, dict[str, Any]] = {}
    for href, text in _ANCHOR_RX.findall(html_text or ""):
        if not _GRANT_LINK_RX.search(href):
            continue
        title = clean_html(text)
        if len(title) < 15 or not _CALL_RX.search(title):
            continue
        url = urljoin(base_url, html_module.unescape(href)).split("?")[0]
        key = url.casefold()
        if key in out:
            continue
        out[key] = {"title": title[:300], "link": url, "pub_date": None}
    return list(out.values())


class FunderGrantsPageAdapter(FunderRSSAdapter):
    """HTML adapter για σελίδες «grants» (SSR links, χωρίς feed)."""

    def __init__(self, key: str, label: str, homepage: str) -> None:
        super().__init__(key, label, feed=homepage, homepage=homepage)

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(
                timeout=45, follow_redirects=True,
                headers={"User-Agent": "TenderSenseBot/1.0 (+fundsense)"}
        ) as client:
            resp = await client.get(self.homepage)
            resp.raise_for_status()
        rows = parse_grants_html(resp.text, self.homepage)
        return rows[: max(1, page_size * max_pages)]


FUNDER_ADAPTERS: list[FunderRSSAdapter] = [
    FunderRSSAdapter(
        "funder_bodossaki", "Ίδρυμα Μποδοσάκη",
        feed="https://www.bodossaki.gr/feed/",
        homepage="https://www.bodossaki.gr/"),
    FunderGrantsPageAdapter(
        "funder_latsis", "Κοινωφελές Ίδρυμα Ι.Σ. Λάτση",
        homepage="https://www.latsis-foundation.org/"),
    # Σημείωση (2/10 live probes): ΓΓΕΚ → **gsri.gov.gr** (το gsrt.gr δεν
    # υπάρχει) — network-blocked από Hetzner· adapter στο `sources/gsri.py`
    # μέσω **SearXNG index (site:gsri.gov.gr)** + Wayback feeds. ΕΣΠΑ
    # Proclamations.aspx: ούτε με Playwright render δεν εμφανίζει items
    # (interaction/session)· SNF/Ωνάση anti-bot.
]
