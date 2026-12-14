"""📰 Euro2day RSS → invest_signals (source=euro2day).

Δωρεάν feeds για οικονομικά νέα/επιχειρήσεις/κλάδους (Media2day: δωρεάν
ΜΟΝΟ για ιδιωτική χρήση — για commercial χρήση θέλει άδεια!). RSS 2.0
parsing με stdlib (xml.etree — ΚΑΝΕΝΑ νέο dependency).

Τα spikes/themes τα «βλέπουν» ΑΥΤΟΜΑΤΑ (scan invest_signals!) — μηδέν
διπλοποίηση μηχανισμού. Upsert μέσω sources.store (checksum + events +
canonical linking δώρο!).
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

SOURCE = "euro2day"
BASE_URL = "https://www.euro2day.gr/rss.ashx"
_UA = "TenderSense/1.0 (+https://tendersense.gr; market-events)"
MAX_ITEMS_PER_FEED = 40

# (όνομα, query) — κατηγορίες αγοράς + tags κλάδων (όπως στο ListRSS.aspx!)
DEFAULT_FEEDS: list[tuple[str, str]] = [
    ("newswire", "catid=148"),
    ("enterprises", "catid=122"),
    ("economy", "catid=124"),
    ("market", "catid=123"),
    ("highlights", "catid=121"),
    ("ase_comment", "catid=151"),
    # 🌍 Γεωπολιτικά/διεθνή (Κόσμος + FT + Thomson) — context για κλάδους!
    ("world", "catid=125"),
    ("ft", "catid=194"),
    ("thomson", "catid=127"),
    ("banks", "chiid=899001"),
    ("energy", "chiid=899003"),
    ("tech_telecoms", "chiid=899012"),
    ("industry", "chiid=899005"),
    ("construct_realestate", "chiid=899007"),
    ("transport", "chiid=899009"),
]


def _clean(html: str) -> str:
    s = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", s).strip()


def parse_rss(xml_text: str) -> list[dict[str, Any]]:
    """Pure: RSS 2.0 → [{title, summary, link, pub_at}] (fail-safe []!)."""
    out: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except Exception:  # noqa: BLE001
        return out
    for item in root.iter("item"):
        def _t(tag: str) -> str:
            el = item.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""

        title = _t("title")
        if not title:
            continue
        pub_at = None
        pub = _t("pubDate")
        if pub:
            try:
                pub_at = parsedate_to_datetime(pub)
                if pub_at.tzinfo is None:
                    pub_at = pub_at.replace(tzinfo=timezone.utc)
            except Exception:  # noqa: BLE001
                pub_at = None
        out.append({
            "title": title[:300],
            "summary": _clean(_t("description"))[:600] or None,
            "link": _t("link"),
            "pub_at": pub_at,
        })
    return out


def item_to_signal(feed_name: str, it: dict[str, Any]) -> dict[str, Any]:
    """Pure: parsed item → invest_signals item (schema του store!)."""
    link = str(it.get("link") or "")
    key = link or str(it.get("title") or "")
    source_id = "euro2day:" + hashlib.sha1(
        key.encode("utf-8")).hexdigest()[:20]
    return {
        "source_id": source_id,
        "source_url": link or None,
        "title": str(it.get("title") or "")[:300],
        "summary": it.get("summary"),
        "signal_type": "news",
        "stage": "news",
        "authority": f"Euro2day · {feed_name}",
        "budget_eur": None,
        "observed_at": it.get("pub_at") or datetime.now(timezone.utc),
        "raw": {"feed": feed_name},
    }


def feeds_from_settings() -> list[tuple[str, str]]:
    """DEFAULT_FEEDS ή override «name:catid=NN,...» από settings."""
    try:
        from backend.config import get_settings

        raw = (getattr(get_settings(), "euro2day_feeds", "") or "").strip()
    except Exception:  # noqa: BLE001
        raw = ""
    if not raw:
        return list(DEFAULT_FEEDS)
    out: list[tuple[str, str]] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        name, _, query = part.partition(":")
        query = query.strip()
        if not query:
            continue
        if not query.startswith(("catid=", "chiid=")):
            query = "catid=" + query
        out.append((name.strip() or query, query))
    return out or list(DEFAULT_FEEDS)


async def ingest_euro2day(db: Any) -> dict[str, Any]:
    """Fetch όλα τα feeds → upsert_signals (dedupe/events/linking δώρο!)."""
    import httpx

    from backend.core.investsense.sources.store import upsert_signals

    feeds = feeds_from_settings()
    total = {"inserted": 0, "updated": 0, "unchanged": 0}
    per: list[dict[str, Any]] = []
    errors: list[str] = []
    async with httpx.AsyncClient(
            timeout=25, follow_redirects=True,
            headers={"User-Agent": _UA}) as c:
        for name, query in feeds:
            raw_items: list[dict[str, Any]] = []
            try:
                r = await c.get(f"{BASE_URL}?{query}")
                if r.status_code == 200:
                    raw_items = parse_rss(r.text)[:MAX_ITEMS_PER_FEED]
                else:
                    errors.append(f"{name}: HTTP {r.status_code}")
            except Exception as exc:  # noqa: BLE001 — ένα feed δεν σπάει όλα
                errors.append(f"{name}: {exc}")
            items = [item_to_signal(name, it) for it in raw_items]
            if items:
                stats = await upsert_signals(db, SOURCE, items)
                for k in total:
                    total[k] += stats.get(k, 0)
            per.append({"feed": name, "items": len(items)})
    return {**total, "feeds": len(feeds), "per_feed": per,
            "errors": errors}
