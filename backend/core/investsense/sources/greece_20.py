"""InvestSense — Greece 2.0 adapter (RRF FINAL RECIPIENTS xlsx).

Πηγή: greece20.gov.gr WordPress media library — το νεότερο
`RRF_FINAL-RECIPIENTS_*.xlsx` (270 φορείς × δράσεις = 700+ MIS actions με
προϋπολογισμό ΤΑΑ). Δομή: A/A | Φορέας | ΑΦΜ | Δράση («16949 - τίτλος») | Π/Υ.
Merged στήλες → carry-forward Φορέας/ΑΦΜ/Ποσό στις επόμενες γραμμές.

Stage = awarded (τελικοί αποδέκτες· τα χρήματα έχουν κατανεμηθεί),
signal_type = funding_program, source_id = g20-{MIS} (φυσικό σταθερό id).
"""
from __future__ import annotations

import hashlib
import io
import re
from typing import Any

import httpx

SOURCE = "greece_20"
MEDIA_API = "https://greece20.gov.gr/wp-json/wp/v2/media"
HEADERS = {"User-Agent": "TenderSenseBot/1.0 (+investsense)"}

_MIS_RX = re.compile(r"^(\d{4,7})\s*[-–]\s*(.+)$")


def parse_recipients_rows(rows: list[Any]) -> list[dict[str, Any]]:
    """Καθαρός parser γραμμών xlsx — carry-forward + split δράσεων (testable).

    Grouping: το ΙΔΙΟ έργο (MIS) εμφανίζεται σε πολλούς φορείς υλοποίησης →
    ένα item ανά MIS με `authorities` λίστα (deterministic checksum).
    """
    out: dict[str, dict[str, Any]] = {}
    cur: dict[str, Any] = {"authority": None, "vat": None, "budget": None}
    header_seen = False
    for row in rows:
        vals = list(row or ())
        while len(vals) < 5:
            vals.append(None)
        aa, authority, vat, action, budget = vals[:5]
        if not any(v is not None for v in vals):
            continue
        if isinstance(aa, str) and aa.strip().upper() in ("A/A", "Α/Α"):
            header_seen = True
            continue
        if not header_seen:
            continue  # τίτλος «Πίνακας Τελικοί Αποδέκτες...»
        if authority not in (None, ""):
            cur["authority"] = str(authority).strip()
        if vat not in (None, ""):
            cur["vat"] = str(vat).strip()
        if isinstance(budget, (int, float)):
            cur["budget"] = float(budget)
        if action in (None, ""):
            continue
        key = str(action).strip()
        if key in out:
            auth = cur["authority"]
            if auth and auth not in out[key]["authorities"]:
                out[key]["authorities"].append(auth)
            continue
        out[key] = {
            "action": key,
            "authority": cur["authority"],
            "authorities": [cur["authority"]] if cur["authority"] else [],
            "vat": cur["vat"],
            "budget": cur["budget"],
        }
    return list(out.values())


class Greece20Adapter:
    SOURCE = SOURCE

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True,
                                     headers=HEADERS) as client:
            resp = await client.get(MEDIA_API, params={
                "search": "RECIPIENTS", "orderby": "date", "order": "desc",
                "per_page": 10})
            resp.raise_for_status()
            url = None
            for item in resp.json() or []:
                u = str(item.get("source_url") or "")
                name = u.rsplit("/", 1)[-1].upper()
                if "FINAL-RECIPIENTS" in name and "TOP-100" not in name:
                    url = u
                    break
            if not url:
                return []
            xl = await client.get(url)
            xl.raise_for_status()
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(xl.content), read_only=True,
                           data_only=True)
        ws = wb[wb.sheetnames[0]]
        rows = [r for r in ws.iter_rows(values_only=True)]
        return parse_recipients_rows(rows)

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        action = str(raw.get("action") or "").strip()
        if not action:
            return None
        m = _MIS_RX.match(action)
        mis = m.group(1) if m else None
        title = (m.group(2) if m else action).strip().strip("-–").strip()
        if len(title) < 5:
            return None
        authority = raw.get("authority") or "Ελλάδα 2.0"
        authorities = sorted({a for a in (raw.get("authorities") or [])
                              if a})
        if mis:
            source_id = f"g20-{mis}"
        else:
            source_id = "g20-" + hashlib.sha1(
                f"{title}|{authority}".encode("utf-8")).hexdigest()[:16]
        return {
            "source_id": source_id,
            "source_url": "https://greece20.gov.gr/lista-entagmenwn-ergwn/",
            "mis": mis,
            "vat": raw.get("vat"),
            "title": title[:300],
            "signal_type": "funding_program",
            "stage": "awarded",
            "authority": str(authority)[:200],
            "authorities": authorities,
            "budget_eur": raw.get("budget"),
            "observed_at": None,  # τα xlsx δεν δίνουν ακριβή ημερομηνία ανά έργο
            "raw": {"kind": "rrf_final_recipients"},
        }


from backend.core.investsense.sources import register  # noqa: E402

register(Greece20Adapter())
