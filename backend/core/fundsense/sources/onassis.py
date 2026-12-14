"""Ίδρυμα Ωνάση (onassis.org) — adapter μέσω Playwright render.

Το site έχει JS challenge (το απλό httpx γυρίζει 212 bytes), αλλά ο **δικός
μας headless Chromium** (Playwright, ήδη εγκατεστημένος) αποδίδει πλήρως τη
σελίδα `/initiatives/scholarships`: προγράμματα υποτροφιών και σύνδεσμοι
open calls. Κρατάμε ΜΟΝΟ σελίδες προγραμμάτων — όχι νέα/past calls.
Provenance: `raw.via="onassis_render"`.
"""
from __future__ import annotations

import html as html_module
import re
from typing import Any

SOURCE = "funder_onassis"
LABEL = "Ίδρυμα Ωνάση"
_PAGE_URL = "https://www.onassis.org/initiatives/scholarships"
_ANCHOR_RX = re.compile(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                        re.S | re.I)
_KEEP_RX = re.compile(
    r"^/(?:initiatives/scholarships|open-calls-past)/"
    r"([a-z0-9][a-z0-9-]{5,})/?$", re.I)
_DROP_RX = re.compile(
    r"past-calls|news|sharer|support-program|onassis-scholars-association",
    re.I)


def _clean(value: Any) -> str:
    return html_module.unescape(
        re.sub(r"\s+", " ", str(value or ""))).strip()


def parse_scholarships_html(html_text: str, *,
                            limit: int = 40) -> list[dict[str, Any]]:
    """Καθαρός parser: rendered HTML → μοναδικά προγράμματα (testable)."""
    out: dict[str, dict[str, Any]] = {}
    for href, text in _ANCHOR_RX.findall(html_text or ""):
        url = html_module.unescape(href).split("?")[0]
        if "onassis.org" not in url and not url.startswith("/"):
            continue
        path = url.split("onassis.org", 1)[-1] if "onassis.org" in url \
            else url
        if _DROP_RX.search(path):
            continue
        match = _KEEP_RX.match(path)
        if not match:
            continue
        slug = match.group(1).casefold()
        title = _clean(re.sub(r"<[^>]+>", " ", text))
        if len(title) < 8 or slug in out:
            continue
        out[slug] = {
            "title": title[:300],
            "link": f"https://www.onassis.org{match.group(0).rstrip('/')}",
            "slug": slug,
            "via": "onassis_render",
        }
        if len(out) >= limit:
            break
    return list(out.values())


async def fetch(*, page_size: int = 100, max_pages: int = 1,
                **_: Any) -> list[dict[str, Any]]:
    try:
        from playwright.async_api import async_playwright
    except Exception:  # noqa: BLE001 — χωρίς browser: καμία εγγραφή
        return []
    html_text = ""
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            try:
                page = await browser.new_page(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64)")
                await page.goto(_PAGE_URL, wait_until="networkidle",
                                timeout=80000)
                await page.wait_for_timeout(10000)
                html_text = await page.content()
            finally:
                await browser.close()
    except Exception:  # noqa: BLE001 — ποτέ δεν ρίχνει το ingest
        return []
    return parse_scholarships_html(html_text,
                                   limit=max(1, page_size * max_pages))


def normalize(raw: dict[str, Any]) -> dict[str, Any] | None:
    title = _clean(raw.get("title"))
    link = str(raw.get("link") or "").rstrip("/")
    slug = str(raw.get("slug") or "").strip().casefold()
    if not title or "onassis.org" not in link or not slug:
        return None
    return {
        "source": SOURCE,
        "source_id": slug,
        "source_url": link,
        "title": title[:300],
        "summary": (f"Πρόγραμμα υποτροφιών Ιδρύματος Ωνάση ({slug}) — από την "
                    "επίσημη σελίδα Scholarships· άνοιξε την ανάρτηση."),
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
        "raw": {"via": str(raw.get("via") or "onassis_render"),
                "slug": slug},
    }
