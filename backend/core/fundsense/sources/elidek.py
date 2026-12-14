"""ΕΛΙΔΕΚ — RSS feed (https://elidek.gr/feed/), χωρίς κλειδί.

Το feed περιέχει κυρίως νέα/ανακοινώσεις· κρατάμε ΜΟΝΟ ό,τι μοιάζει με
χρηματοδοτική πρόσκληση (deterministic markers) και κόβουμε θέσεις/εκδηλώσεις.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from backend.core.fundsense.bridge import _norm_greek
from backend.core.fundsense.discover import extract_deadline

SOURCE = "elidek"
_FEED_URL = "https://elidek.gr/feed/"
# WordPress REST API: το feed κουβαλά μόνο τα 10 τελευταία νέα — οι
# προκηρύξεις ζουν σε posts/pages και τις βρίσκουμε με search.
_WP_API = "https://www.elidek.gr/wp-json/wp/v2"
_WP_SEARCHES = ("προκήρυξη", "πρόσκληση", "χρηματοδότηση")

_INCLUDE = re.compile(r"προσκλησ|χρηματοδοτ|υποτροφι|προγραμμα|χρηματοδοτησ")
_EXCLUDE = re.compile(
    r"θεσε|αποσπασ|προσληψ|ενδιαφεροντ|δελτιο|συνεδρι|ημεριδ|εκδηλωσ|"
    r"συμμετοχ|βραβει|χριστουγενν")


async def fetch(**_: Any) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        resp = await client.get(_FEED_URL)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        items: list[dict[str, Any]] = []
        for it in root.findall(".//item"):
            items.append({
                "title": (it.findtext("title") or "").strip(),
                "link": (it.findtext("link") or "").strip(),
                "pubDate": (it.findtext("pubDate") or "").strip(),
                "description": (it.findtext("description") or "").strip(),
            })
        # + WP REST: προκηρύξεις πέρα από τα 10 τελευταία νέα του feed.
        seen = {str(i.get("link") or "").rstrip("/").casefold()
                for i in items}
        try:
            for extra in await fetch_web_calls(client):
                key = str(extra.get("link") or "").rstrip("/").casefold()
                if key and key not in seen:
                    seen.add(key)
                    items.append(extra)
        except Exception:  # noqa: BLE001 — το feed παραμένει λειτουργικό
            pass
        return items


def _clean_html(value: Any) -> str:
    import html as html_module

    text = html_module.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_wp_items(payload: Any) -> list[dict[str, Any]]:
    """Καθαρός parser WP REST payload → raw items (testable)."""
    out: list[dict[str, Any]] = []
    if not isinstance(payload, list):
        return out
    for row in payload:
        if not isinstance(row, dict):
            continue
        title = _clean_html((row.get("title") or {}).get("rendered")
                            if isinstance(row.get("title"), dict)
                            else row.get("title"))
        link = str(row.get("link") or "").strip()
        date = str(row.get("date") or row.get("date_gmt") or "").strip()
        excerpt = _clean_html((row.get("excerpt") or {}).get("rendered")
                              if isinstance(row.get("excerpt"), dict)
                              else row.get("excerpt"))
        if title and link:
            out.append({"title": title, "link": link, "pubDate": date,
                        "description": excerpt, "kind": "wp"})
    return out


async def fetch_web_calls(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Προκηρύξεις από WP REST (posts + pages) — dedupe ανά permalink."""
    found: dict[str, dict[str, Any]] = {}
    for query in _WP_SEARCHES:
        for etype in ("posts", "pages"):
            resp = await client.get(
                f"{_WP_API}/{etype}",
                params={"search": query, "per_page": 30,
                        "_fields": "title,link,date,excerpt"})
            if resp.status_code != 200:
                continue
            for item in parse_wp_items(resp.json()):
                key = item["link"].rstrip("/").casefold()
                found[key] = item
    return list(found.values())


def _parse_rfc822(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def is_funding_item(title: str) -> bool:
    norm = _norm_greek(title)
    if _EXCLUDE.search(norm):
        return False
    return bool(_INCLUDE.search(norm))


def normalize(raw: dict[str, Any]) -> dict[str, Any] | None:
    title = str(raw.get("title") or "").strip()
    link = str(raw.get("link") or "").strip()
    if not title or not link or not is_funding_item(title):
        return None
    published = _parse_rfc822(str(raw.get("pubDate") or ""))
    description = str(raw.get("description") or "")
    deadline = extract_deadline(f"{title} {description}", published)
    return {
        "source": SOURCE,
        "source_id": link.rstrip("/").split("/")[-1] or link,
        "source_url": link,
        "title": title[:300],
        "summary": description[:500] or None,
        "instrument_family": "grant",
        "program": "ΕΛΙΔΕΚ",
        "topic": None,
        "region": "Ελλάδα",
        "country_scope": ["GR"],
        "deadline": deadline,
        "opens_at": published,
        "budget_eur": None,
        "funding_rate": None,
        "call_status": "unknown",
        "eligibility_rules": [],
        "evidence_required": [],
        "raw": {"pubDate": raw.get("pubDate"),
                "type": raw.get("kind") or "rss"},
    }
