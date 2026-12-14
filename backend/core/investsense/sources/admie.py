"""InvestSense — ΑΔΜΗΕ adapter (έργα μεταφοράς & διασυνδέσεις).

Πηγή: admie.gr — σελίδες `/erga` (έργα), `/erga/syghrimatodotoymena-erga`
(συγχρηματοδοτούμενα), `/erga/erga-diasyndeseis` (διασυνδέσεις). Οι τίτλοι
έργων είναι σε `<h2>` (τα junk — «Ακολουθήστε μας» κ.λπ. — είναι h3/footer).
Signals = έργα υπό ανάπτυξη/σχεδιασμό (Κρήτη-Αττική, Κυκλάδες Δ΄, ΚΥΤ...)
— πολύ πρώιμα infrastructure signals (το 10ετές πρόγραμμα = 9 δισ. € έως 2036).
"""
from __future__ import annotations

import hashlib
import html as html_module
import re
from typing import Any

import httpx

from backend.core.fundsense.sources.funders import clean_html

SOURCE = "admie"
BASE = "https://www.admie.gr"
PAGES = (
    "/erga/syghrimatodotoymena-erga",
    "/erga/erga-diasyndeseis",
    "/erga",
)
HEADERS = {"User-Agent": "TenderSenseBot/1.0 (+investsense)"}

_H2_RX = re.compile(r"<h2[^>]*>(.*?)</h2>", re.S)
_TAG_RX = re.compile(r"<[^>]+>")

_SKIP_SUBSTR = ("ακολουθ", "λογοτυπ", "podcast", "οδηγιεσ χρησησ", "footer")


def parse_admie_page(html_text: str) -> list[dict[str, Any]]:
    """Καθαρός parser — μοναδικά έργα από τα <h2> (testable)."""
    out: dict[str, dict[str, Any]] = {}
    for raw in _H2_RX.findall(html_text or ""):
        title = clean_html(html_module.unescape(raw)).strip()
        if len(title) < 8:
            continue
        low = title.casefold().replace("ή", "η").replace("ό", "ο")
        if any(k in low for k in _SKIP_SUBSTR):
            continue
        key = title.casefold()
        if key in out:
            continue
        out[key] = {"title": title[:300]}
    return list(out.values())


class AdmieAdapter:
    SOURCE = SOURCE

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                     headers=HEADERS) as client:
            for path in PAGES:
                try:
                    resp = await client.get(BASE + path)
                    resp.raise_for_status()
                except Exception:  # noqa: BLE001 — μία σελίδα δεν ρίχνει τις άλλες
                    continue
                for item in parse_admie_page(resp.text):
                    key = item["title"].casefold()
                    if key in seen:
                        continue
                    seen.add(key)
                    item["page"] = path
                    rows.append(item)
        return rows[: max(1, page_size * max_pages)]

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        title = str(raw.get("title") or "").strip()
        if len(title) < 8:
            return None
        page = str(raw.get("page") or "/erga")
        return {
            "source_id": "admie-" + hashlib.sha1(
                title.encode("utf-8")).hexdigest()[:16],
            "source_url": BASE + page,
            "title": title[:300],
            "signal_type": "infrastructure",
            "stage": "planning",
            "authority": "ΑΔΜΗΕ",
            "budget_eur": None,
            "observed_at": None,
            "raw": {"kind": "admie_project", "page": page},
        }


from backend.core.investsense.sources import register  # noqa: E402

register(AdmieAdapter())
