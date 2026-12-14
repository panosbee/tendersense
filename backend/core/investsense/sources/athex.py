"""InvestSense — ATHEX (Euronext Athens) adapter — corporate announcements.

Πηγή: athens.euronext.com (JS/Drupal views) — χρειάζεται **Playwright render**
(το υπάρχει στο venv). Τα items: «ΕΤΑΙΡΕΙΑ + ΤΙΤΛΟΣ ΑΝΑΚΟΙΝΩΣΗΣ» + ημερομηνία
(αγορές ιδίων μετοχών, κεφαλαιακές πράξεις, εξαγορές...). signal_type=
corporate_action, stage=announced.
Χρήση: εταιρικές πράξεις εισηγμένων (M&A/capital-markets intelligence).
"""
from __future__ import annotations

import hashlib
import html as html_module
import re
from typing import Any

from backend.core.fundsense.sources.funders import clean_html

SOURCE = "athex"
URL = ("https://athens.euronext.com/el/more-options/"
       "announcements-companies")
HEADERS = {"User-Agent": "TenderSenseBot/1.0 (+investsense)"}

_ROW_RX = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_LINK_RX = re.compile(
    r'href="(/el/more-options/announcements/[a-z0-9-]{8,}[^"]*)"', re.I)
_DATE_RX = re.compile(
    r'views-field-created[^>]*>\s*([^<]{4,30})', re.I)


def parse_athex_rows(html_text: str) -> list[dict[str, Any]]:
    """Καθαρός parser rows — εταιρεία+τίτλος+ημερομηνία+link (testable)."""
    out: dict[str, dict[str, Any]] = {}
    for row in _ROW_RX.findall(html_text or ""):
        m = _LINK_RX.search(row)
        if not m:
            continue
        link_path = m.group(1)
        text = clean_html(html_module.unescape(row))
        # ΠΡΟΣΟΧΗ: η ημερομηνία βρίσκεται στο RAW row (class attr στο clean
        # text δεν υπάρχει) — μετά κόβουμε το clean text σε αυτή.
        dm = _DATE_RX.search(row)
        date = dm.group(1).strip() if dm else None
        # Το κείμενο = «ΕΤΑΙΡΕΙΑ ΤΙΤΛΟΣ [ημερομηνία] ...»
        if dm:
            title = text[:text.find(dm.group(1))].strip(" |·")
        else:
            title = text.strip()
        # cleanup: trailing ημερομηνίες «02-10-2026 18:04» / «02/10/2026»
        title = re.sub(r"\s+\d{2}[-/]\d{2}[-/]\d{4}(\s+\d{2}:\d{2})?.*$",
                       "", title).strip()
        key = link_path
        if key in out or len(title) < 15:
            continue
        out[key] = {
            "title": title[:300],
            "path": link_path.split("?")[0],
            "date": date,
        }
    return list(out.values())


class AthexAdapter:
    SOURCE = SOURCE

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        try:
            from playwright.async_api import async_playwright

            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page()
                try:
                    await page.goto(URL, wait_until="networkidle",
                                    timeout=60000)
                    await page.wait_for_timeout(2000)
                    html = await page.content()
                finally:
                    await browser.close()
        except Exception:  # noqa: BLE001 — ποτέ δεν ρίχνει το ingest
            return []
        return parse_athex_rows(html)[: max(1, page_size * max_pages)]

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        title = str(raw.get("title") or "").strip()
        path = str(raw.get("path") or "").strip()
        if len(title) < 15 or not path:
            return None
        url = "https://athens.euronext.com" + path
        return {
            "source_id": "athex-" + hashlib.sha1(
                url.encode("utf-8")).hexdigest()[:16],
            "source_url": url,
            "title": title[:300],
            "signal_type": "corporate_action",
            "stage": "announced",
            "authority": "Euronext Athens (Χ.Α.)",
            "budget_eur": None,
            "observed_at": None,
            "raw": {"kind": "athex_announcement", "date": raw.get("date")},
        }


from backend.core.investsense.sources import register  # noqa: E402

register(AthexAdapter())
