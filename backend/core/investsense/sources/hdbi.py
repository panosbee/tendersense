"""InvestSense — HDBI/ΕΑΤΕ adapter (VC/PE funds & Calls for Expression of Interest).

Πηγή: hdbi.gr WordPress REST — custom types:
- `cfeoi` (Calls for EoI): προκηρύξεις συμμετοχής (co-investment, green funds...)
- `portfolio_fund` (Portfolio Funds): τα VC/PE ταμεία υπό διαχείριση
- `press_release`: ανακοινώσεις
Επειδή είναι πολλαπλά endpoints, γίνεται override του fetch — το parsing/
normalize έρχεται αυτούσιο από τον WPPostsAdapter.
"""
from __future__ import annotations

import httpx

from backend.core.investsense.sources.base import WPPostsAdapter

SOURCE = "hdbi"
ENDPOINTS = (
    "https://hdbi.gr/wp-json/wp/v2/cfeoi",
    "https://hdbi.gr/wp-json/wp/v2/portfolio_fund",
)


class HdbiAdapter(WPPostsAdapter):
    SOURCE = SOURCE
    API = ENDPOINTS[0]  # για συμβατότητα
    SIGNAL_TYPE = "funding_program"
    AUTHORITY = "HDBI (Ελληνική Αναπτυξιακή Τράπεζα Επενδύσεων)"

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[list[dict]]:
        per_page = min(50, max(1, page_size * max_pages))
        params = {
            "per_page": per_page,
            "orderby": "date",
            "order": "desc",
            "_fields": "id,date,link,title,excerpt",
        }
        rows: list[dict] = []
        seen: set[str] = set()
        async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                     headers=self.HEADERS) as client:
            for url in ENDPOINTS:
                try:
                    resp = await client.get(url, params=params)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception:  # noqa: BLE001 — ένα endpoint δεν ρίχνει τα άλλα
                    continue
                for item in data if isinstance(data, list) else []:
                    link = str(item.get("link") or "")
                    if not link or link in seen:
                        continue
                    seen.add(link)
                    item["_endpoint"] = url.rsplit("/", 1)[-1]
                    rows.append(item)
        return rows


from backend.core.investsense.sources import register  # noqa: E402

register(HdbiAdapter())
