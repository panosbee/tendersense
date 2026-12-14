"""InvestSense — PPP Unit adapter (Μονάδα ΣΔΙΤ, Υπ. Οικονομικών).

Πηγή: https://pppunit.minfin.gov.gr — ανακοινώσεις + έργα ΣΔΙΤ. Είναι από τα
πρώτα «early signals»: «Έναρξη διαγωνιστικής διαδικασίας», «δεσμευτικές
προσφορές» κ.λπ. — στάδια που προηγούνται του ΚΗΜΔΗΣ.

Deterministic parsing (stdlib regex + clean_html) — καμία εξάρτηση.
Stage detection: συντηρητικοί κανόνες από τον τίτλο (ποτέ LLM εδώ).
"""
from __future__ import annotations

import hashlib
import html as html_module
import re
from typing import Any

import httpx

from backend.core.fundsense.sources.funders import clean_html
from backend.core.investsense.sources.base import now_utc

SOURCE = "ppp_unit"
BASE = "https://pppunit.minfin.gov.gr"
PAGES = (
    ("/el/sdit/anakoinoseis", "announcement"),
    ("/el/sdit/erga", "project"),
)
HEADERS = {"User-Agent": "TenderSenseBot/1.0 (+investsense)"}

_ANCHOR_RX = re.compile(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)

# Stage rules — ΣΥΝΤΗΡΗΤΙΚΑ (ο «δεσμευτικών προσφορών» τίτλος ΔΕΝ είναι award).
_STAGE_RULES: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"ανάθεσ|αναδείχθηκε ανάδοχος|υπεγράφη|υπογραφ\w+ (της )?σύμβασ",
                re.I), "awarded"),
    (re.compile(r"δεσμευτικ\w+ (οικονομικ\w+ )?προσφορ|ολοκληρώθηκε.*(προσφορ|διαδικασ)",
                re.I), "tender"),
    (re.compile(r"έναρξη|προκήρυξ|διαγωνιστικ\w+ διαδικασία|υποβολ\w+ (προσφορ|εκδήλωσης)|"
                r"δημοπράτησ", re.I), "tender"),
    (re.compile(r"ενδιαφέρον|διαβούλευση|προμελέτ|ωρίμανση|σκοπιμότητ", re.I),
     "market_testing"),
)


def _detect_stage(title: str) -> str:
    for rx, stage in _STAGE_RULES:
        if rx.search(title):
            return stage
    return "announced"


def parse_ppp_page(html_text: str, kind: str) -> list[dict[str, Any]]:
    """Καθαρός parser σελίδας → μοναδικά items με slug-links (testable)."""
    from urllib.parse import urljoin

    out: dict[str, dict[str, Any]] = {}
    list_urls = {f"{BASE}{path}".rstrip("/") for path, _k in PAGES}
    for href, inner in _ANCHOR_RX.findall(html_text or ""):
        url = urljoin(BASE + "/", html_module.unescape(href))
        url = url.split("?")[0].split("#")[0].rstrip("/")
        if not url.startswith(f"{BASE}/el/sdit/"):
            continue
        if url in list_urls:
            continue  # η ίδια η λίστα, όχι item
        title = clean_html(inner)
        if len(title) < 15:
            continue
        key = url.casefold()
        if key in out:
            continue
        out[key] = {"title": title[:300], "link": url, "kind": kind}
    return list(out.values())


class PPPUnitAdapter:
    SOURCE = SOURCE

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                     headers=HEADERS) as client:
            for path, kind in PAGES:
                try:
                    resp = await client.get(f"{BASE}{path}")
                    resp.raise_for_status()
                except Exception:  # noqa: BLE001 — μία σελίδα δεν ρίχνει την άλλη
                    continue
                rows.extend(parse_ppp_page(resp.text, kind))
        return rows[: max(1, page_size * max_pages)]

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        title = clean_html(raw.get("title")).strip()
        link = str(raw.get("link") or "").strip()
        if not link or len(title) < 18:
            return None
        stage = _detect_stage(title)
        return {
            "source_id": hashlib.sha1(link.encode("utf-8")).hexdigest()[:20],
            "source_url": link,
            "title": title[:300],
            "signal_type": "ppp",
            "stage": stage,
            "authority": "Υπουργείο Οικονομικών — Μονάδα ΣΔΙΤ",
            "budget_eur": None,
            "observed_at": now_utc(),
            "raw": {"kind": raw.get("kind"), "page": BASE},
        }


from backend.core.investsense.sources import register  # noqa: E402

register(PPPUnitAdapter())
