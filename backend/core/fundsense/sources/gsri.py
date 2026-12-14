"""ΓΓΕΚ (gsri.gov.gr) — adapter μέσω ανοιχτών μηχανισμών.

ΓΙΑΤΙ: το gsri.gov.gr είναι network-blocked από Hetzner (ούτε σε IP/80 δεν
απαντά· HTTPS μέσω Tor αποτυγχάνει· το Internet Archive έχει σταματήσει να
το αρχειοθετεί από 10/2025). Λύση με 100% open-source stack:

1. **SearXNG (δικό μας, self-hosted)**: `site:gsri.gov.gr` + λέξεις-κλειδιά —
   τα upstream engines (Google/Bing/DDG) έχουν φρέσκο index της ΓΓΕΚ. Παίρνουμε
   τίτλο/URL/απόσπασμα, χωρίς να χρειάζεται να φτάσουμε στο site.
2. **Wayback RSS snapshots** του `/feed/` ως ιστορικό συμπλήρωμα.

Provenance: κάθε εγγραφή κουβαλά `raw.via` (`searxng` | `wayback`) — καμία
σιωπηλή αλλοίωση, ο χρήστης ξέρει από πού ήρθε.
"""
from __future__ import annotations

import hashlib
import html as html_module
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

SOURCE = "funder_gsri"
LABEL = "ΓΓΕΚ — Γενική Γραμματεία Έρευνας & Καινοτομίας"
_SEARX_DEFAULT = "http://127.0.0.1:8888"
_SEARX_QUERIES = (
    "site:gsri.gov.gr προκήρυξη",
    "site:gsri.gov.gr πρόσκληση",
    "site:gsri.gov.gr χρηματοδότηση",
    "site:gsri.gov.gr υποτροφία",
)
_WAYBACK_AVAILABLE = "https://archive.org/wayback/available"
_WAYBACK_FEED = "gsri.gov.gr/feed/"

_INCLUDE = re.compile(r"προκηρ|πρόσκλ|προσκλησ|χρηματοδοτ|πρόγραμμα|"
                      r"υποτροφ|χρηματοδότησ|grant|call", re.I)
_EXCLUDE = re.compile(r"θεσε|απόσπασ|αποσπασ|προσληψ|δελτιο|δελτίο|"
                      r"ημεριδ|εκδηλωσ|συνεδρι|βραβει|χριστουγενν|"
                      r"ανακοινωση αποτελεσματων", re.I)
_ANCHOR_RX = re.compile(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                        re.S | re.I)
_ORIG_URL_RX = re.compile(r"(https?://gsri\.gov\.gr/[^\"'?#\s]+)", re.I)
_BAD_PATH_TOKENS = ("/category/", "/wp-", "/newsletter", "/en/", "/tag/",
                    "/author/", "/feed/", "/page/")


def _fold(text: str) -> str:
    value = unicodedata.normalize("NFD", str(text or "").casefold())
    return "".join(ch for ch in value if unicodedata.category(ch) != "Mn")


def is_funding_item(title: str) -> bool:
    text = _fold(title)
    if _EXCLUDE.search(text):
        return False
    return bool(_INCLUDE.search(text))


def _is_article_url(url: str) -> bool:
    """Slug-level ανάρτηση (με παύλες), όχι index/category σελίδα."""
    path = url.split("gsri.gov.gr", 1)[-1]
    low = path.casefold()
    if any(token in low for token in _BAD_PATH_TOKENS):
        return False
    slug = path.rstrip("/").rsplit("/", 1)[-1]
    return len(slug) >= 15 and "-" in slug


def parse_searx_results(
    payload: dict[str, Any], *, limit: int = 40,
) -> list[dict[str, Any]]:
    """Καθαρός parser: SearXNG JSON → article-like ΓΓΕΚ εγγραφές (testable)."""
    out: dict[str, dict[str, Any]] = {}
    for row in (payload or {}).get("results") or []:
        url = str(row.get("url") or "").split("?")[0].rstrip("/")
        if "gsri.gov.gr" not in url or not _is_article_url(url):
            continue
        title = html_module.unescape(
            re.sub(r"\s+", " ", str(row.get("title") or "")).strip())
        if len(title) < 15:
            continue
        slug = url.rsplit("/", 1)[-1].casefold()
        if slug in out:
            continue
        out[slug] = {
            "title": title[:300],
            "link": url,
            "snippet": str(row.get("content") or "").strip()[:400],
            "via": "searxng",
        }
        if len(out) >= limit:
            break
    return list(out.values())


def parse_wayback_posts(html_text: str, *, snapshot_ts: str | None = None,
                        limit: int = 40) -> list[dict[str, Any]]:
    """Καθαρός parser: snapshot HTML σελίδας → posts (testable)."""
    out: dict[str, dict[str, Any]] = {}
    for href, text in _ANCHOR_RX.findall(html_text or ""):
        unwrapped = html_module.unescape(href)
        match = _ORIG_URL_RX.search(unwrapped)
        if not match:
            continue
        url = match.group(1).rstrip("/")
        if not _is_article_url(url):
            continue
        title = html_module.unescape(
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip())
        if len(title) < 15:
            continue
        slug = url.rsplit("/", 1)[-1].casefold()
        if slug in out:
            continue
        out[slug] = {"title": title[:300], "link": url,
                     "snapshot_ts": snapshot_ts, "via": "wayback"}
        if len(out) >= limit:
            break
    return list(out.values())


def _sanitize_xml(text: str) -> str:
    return re.sub(r"&(?![a-zA-Z#0-9]+;)", "&amp;", text or "")


def parse_wayback_feed(xml_text: str, *, snapshot_ts: str | None = None,
                       limit: int = 40) -> list[dict[str, Any]]:
    """Καθαρός parser: Wayback snapshot του RSS feed (testable)."""
    try:
        root = ET.fromstring(_sanitize_xml(xml_text))
    except ET.ParseError:
        return []
    out: dict[str, dict[str, Any]] = {}
    for item in root.iter("item"):
        title = html_module.unescape((item.findtext("title") or "").strip())
        link = (item.findtext("link") or "").strip().rstrip("/")
        if not title or not link or "gsri.gov.gr" not in link:
            continue
        slug = link.rsplit("/", 1)[-1].casefold()
        if slug in out:
            continue
        out[slug] = {"title": title[:300], "link": link,
                     "pub_date": (item.findtext("pubDate") or "").strip(),
                     "snapshot_ts": snapshot_ts, "via": "wayback"}
        if len(out) >= limit:
            break
    return list(out.values())


async def _fetch_searx() -> list[dict[str, Any]]:
    from backend.core.fundsense.sources.searx_index import site_search

    rows = await site_search(_SEARX_QUERIES)
    return parse_searx_results({"results": rows})


async def _fetch_wayback_feed() -> list[dict[str, Any]]:
    async with httpx.AsyncClient(
            timeout=60, follow_redirects=True,
            headers={"User-Agent": "TenderSenseBot/1.0 (+fundsense)"}
    ) as client:
        resp = await client.get(_WAYBACK_AVAILABLE,
                                params={"url": _WAYBACK_FEED})
        resp.raise_for_status()
        closest = ((resp.json().get("archived_snapshots") or {})
                   .get("closest") or {})
        if not closest.get("available"):
            return []
        ts = str(closest.get("timestamp") or "")
        url = re.sub(r"/web/(\d+)/", r"/web/\1id_/",
                     str(closest.get("url") or ""))
        snapshot = await client.get(url)
        snapshot.raise_for_status()
    return parse_wayback_feed(snapshot.text, snapshot_ts=ts)


async def fetch(*, page_size: int = 100, max_pages: int = 1,
                **_: Any) -> list[dict[str, Any]]:
    cap = max(1, page_size * max_pages)
    items: dict[str, dict[str, Any]] = {}
    for loader in (_fetch_searx, _fetch_wayback_feed):
        try:
            for row in await loader():
                slug = str(row.get("link") or "").rsplit("/", 1)[-1].casefold()
                if slug:
                    items.setdefault(slug, row)
        except Exception:  # noqa: BLE001 — η μία πηγή δεν ρίχνει την άλλη
            continue
    return list(items.values())[:cap]


def _parse_date(value: str) -> datetime | None:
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


def normalize(raw: dict[str, Any]) -> dict[str, Any] | None:
    title = str(raw.get("title") or "").strip()
    link = str(raw.get("link") or "").strip()
    if not title or not link or not is_funding_item(title):
        return None
    via = str(raw.get("via") or "searxng")
    snapshot_ts = str(raw.get("snapshot_ts") or "")
    published = _parse_date(str(raw.get("pub_date") or ""))
    if published is None and len(snapshot_ts) >= 8:
        try:
            published = datetime.strptime(snapshot_ts[:8], "%Y%m%d").replace(
                tzinfo=timezone.utc)
        except ValueError:
            published = None
    snippet = str(raw.get("snippet") or "").strip()
    if via == "wayback":
        summary = (f"Ανακοίνωση ΓΓΕΚ (Wayback snapshot "
                   f"{snapshot_ts[:8] or '—'}) — άνοιξε την αρχική ανάρτηση.")
    else:
        summary = ("Ανακοίνωση ΓΓΕΚ (ευρετήριο αναζήτησης: site:gsri.gov.gr) "
                   "— άνοιξε την αρχική ανάρτηση.")
    if snippet:
        summary = f"{snippet[:300]} · {summary}"
    slug = link.rstrip("/").rsplit("/", 1)[-1]
    source_id = slug or hashlib.sha1(link.encode()).hexdigest()[:20]
    return {
        "source": SOURCE,
        "source_id": source_id,
        "source_url": link,
        "title": title[:300],
        "summary": summary[:500],
        "instrument_family": "grant",
        "program": LABEL,
        "topic": None,
        "region": "Ελλάδα",
        "country_scope": ["GR"],
        "deadline": None,
        "opens_at": published,
        "budget_eur": None,
        "funding_rate": None,
        "call_status": "forecast",
        "eligibility_rules": [],
        "evidence_required": [],
        "raw": {"via": via, "snapshot_ts": snapshot_ts,
                "pub_date": raw.get("pub_date")},
    }
