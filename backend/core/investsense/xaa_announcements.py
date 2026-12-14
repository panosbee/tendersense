"""🏛 Ανακοινώσεις ΧΑ (Euronext Athens) → invest_signals.

Η σελίδα έχει anti-bot (curl = stripped HTML!) — ΜΟΝΟ browser.
Playwright chromium είναι ΗΔΗ εγκατεστημένο στον server. 12 τελευταίες
ανά σελίδα· scheduler 30' → καλύπτει τη ροή. Τα signals τροφοδοτούν
ΑΥΤΟΜΑΤΑ spikes/themes/evidence/early-warnings (invest_signals scan!).
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

logger = logging.getLogger(__name__)

SOURCE = "xa_announcements"
PAGE_URL = ("https://athens.euronext.com/el/more-options/"
            "announcements-companies")
BASE = "https://athens.euronext.com"

_TYPE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("voting_rights", ("ΔΙΚΑΙΩΜΑΤΩΝ ΨΗΦΟΥ", "VOTING RIGHTS")),
    ("treasury", ("ΙΔΙΩΝ ΜΕΤΟΧΩΝ", "TREASURY SHARES")),
    ("agm", ("ΓΕΝΙΚΗΣ ΣΥΝΕΛΕΥΣΗΣ", "GENERAL MEETING", "AGM")),
    ("dividend", ("ΜΕΡΙΣΜΑ", "DIVIDEND")),
    ("mna", ("ΕΞΑΓΟΡΑ", "ΣΥΓΧΩΝΕΥΣΗ", "MERGER", "ACQUISITION", "ΠΩΛΗΣΗ",
             "ΠΡΟΣΥΜΦΩΝΟ")),
    ("stake", ("ΑΠΟΚΤΗΣΗ", "ΑΓΟΡΑ ΙΔΙΩΝ", "SHAREHOLDING",
               "ΜΕΤΑΒΟΛΗ ΠΟΣΟΣΤΟΥ")),
]


def classify(title: str) -> str:
    """Pure: τίτλος ανακοίνωσης → signal_type (deterministic!)."""
    t = (title or "").upper()
    for kind, kws in _TYPE_RULES:
        if any(k in t for k in kws):
            return kind
    return "announcement"


def _parse_dt(raw: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def parse_rows(html: str) -> list[dict[str, Any]]:
    """Pure: πίνακας HTML → [{issuer, title, url, published_at}]."""
    out: list[dict[str, Any]] = []
    if not html:
        return out
    try:
        from selectolax.parser import HTMLParser

        tree = HTMLParser(html)
        rows = tree.css("table.view-table tbody tr") or \
            tree.css("table tbody tr")
        seen: set[str] = set()
        for tr in rows:
            issuer_el = tr.css_first("td.views-field-field-issuer")
            a = tr.css_first("td.views-field-title a")
            t_el = tr.css_first("td.views-field-created time")
            if a is None:
                continue
            issuer = (issuer_el.text(strip=True) if issuer_el else "").strip()
            title = (a.text(strip=True) or "").strip()
            if not title:
                continue
            dedup = (issuer + "|" + title)[:200]
            if dedup in seen:
                continue
            seen.add(dedup)
            href = (a.attributes.get("href") or "").strip()
            url = urljoin(BASE, href) if href else None
            dt = None
            if t_el is not None:
                dt = _parse_dt(t_el.attributes.get("datetime") or "")
                if dt is None:
                    m = re.match(
                        r"(\d{1,2})-(\d{1,2})-(\d{4})\s+(\d{1,2}):(\d{2})",
                        (t_el.text(strip=True) or ""))
                    if m:
                        from datetime import timedelta
                        from datetime import timezone as _tz

                        try:
                            dt = datetime(
                                int(m.group(3)), int(m.group(2)),
                                int(m.group(1)), int(m.group(4)),
                                int(m.group(5)),
                                tzinfo=_tz(timedelta(hours=3)))  # EEST!
                        except ValueError:
                            dt = None
            out.append({"issuer": issuer[:160], "title": title[:300],
                        "url": url,
                        "published_at": dt or datetime.now(timezone.utc)})
    except Exception as exc:  # noqa: BLE001 — fail-safe
        logger.warning("xa announcements parse skipped: %s", exc)
    return out


async def fetch_page_html(timeout_ms: int = 45000) -> str:
    """Κατέβασε τον πίνακα με chromium (anti-bot: curl ΔΕΝ δουλεύει!)."""
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = await browser.new_page()
            await page.goto(PAGE_URL, wait_until="domcontentloaded",
                            timeout=timeout_ms)
            await page.wait_for_selector(
                "table.view-table tbody tr", timeout=20000)
            return await page.locator("table.view-table").first.evaluate(
                "el => el.outerHTML")
        finally:
            await browser.close()


async def ingest_xaa_announcements(db: Any) -> dict[str, Any]:
    """Fetch + parse + upsert (checksum/events/linking δώρο!)."""
    from backend.core.investsense.sources.store import upsert_signals

    try:
        html = await fetch_page_html()
    except Exception as exc:  # noqa: BLE001
        logger.warning("xa announcements fetch failed: %s", exc)
        return {"items": 0, "inserted": 0, "updated": 0, "unchanged": 0,
                "errors": [str(exc)[:200]]}

    rows = parse_rows(html)
    items: list[dict[str, Any]] = []
    for r in rows:
        key = r.get("url") or (r.get("issuer", "") + "|" + r.get("title", ""))
        sid = "xa:" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
        items.append({
            "source_id": sid,
            "source_url": r.get("url"),
            "title": r.get("title") or "",
            "summary": None,
            "signal_type": classify(r.get("title") or ""),
            "stage": "announcement",
            "authority": f"ΧΑ · {r.get('issuer') or '—'}"[:200],
            "budget_eur": None,
            "observed_at": r.get("published_at"),
            "raw": {"issuer": r.get("issuer") or ""},
        })
    if not items:
        return {"items": 0, "inserted": 0, "updated": 0, "unchanged": 0,
                "errors": []}
    stats = await upsert_signals(db, SOURCE, items)
    return {**stats, "items": len(items), "errors": []}
