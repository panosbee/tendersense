"""InvestSense — ΕΣΠΑ 2021-2027 adapter (Κατάλογος Πράξεων, .xls).

Πηγή: espa.gr List_of_Operations.aspx → νεότερο xls στο /el/Documents/.
48.260 πράξεις συνολικά· κρατάμε όσες ΞΕΚΙΝΗΣΑΝ από `espa_min_start_year`
(config, default 2026) — τα «έρχονται/τρέχουν τώρα». Πλούσια πεδία:
δικαιούχος (BENEF_NAME + ΑΦΜ/ID), **ανάδοχος (CONTRACTOR_NAME!)**,
TOTAL_COST, EU_CONTRIBUTION, FUND, ολοκλήρωση.

Stage: awarded αν υπάρχει ανάδοχος, αλλιώς planning.
Το .xls (παλιό format) απαιτεί xlrd· το parse γίνεται ΜΟΝΟ στο ingest
process (scheduler) — 97MB, ~1-2GB RAM προσωρινά, μετά gc.
"""
from __future__ import annotations

import hashlib
import io
import re
from typing import Any

import httpx

from backend.core.investsense.sources.base import now_utc

SOURCE = "espa"
PAGE_URL = "https://www.espa.gr/el/Pages/List_of_Operations.aspx"
HEADERS = {"User-Agent": "TenderSenseBot/1.0 (+investsense)"}

_XLS_RX = re.compile(
    r"/el/Documents/List_of_Operations_(\d{4})_(\d{4})\.xls", re.I)


def _to_year(value: Any, datemode: int = 0) -> int | None:
    """Excel serial ή string ημερομηνία → έτος."""
    if isinstance(value, (int, float)) and value > 40000:
        try:
            from xlrd.xldate import xldate_as_datetime

            return xldate_as_datetime(float(value), datemode).year
        except Exception:  # noqa: BLE001
            return None
    m = re.search(r"(20\d{2})", str(value or ""))
    return int(m.group(1)) if m else None


def parse_espa_rows(rows: list[tuple], *, min_year: int,
                    datemode: int = 0) -> list[dict[str, Any]]:
    """Καθαρός parser (testable) — headers + φίλτρο έτους έναρξης."""
    out: list[dict[str, Any]] = []
    if not rows:
        return out
    headers = [str(h or "").strip() for h in rows[0]]
    try:
        i_op = headers.index("OPERATION ID")
        i_name = headers.index("OPERATION NAME")
        i_start = headers.index("OPERATION START DATE")
        i_cost = headers.index("TOTAL_COST_OPERATION")
        i_ben = headers.index("BENEF_NAME")
        i_ben_id = headers.index("BENEFICIARY ID")
        i_contractor = headers.index("CONTRACTOR_NAME")
        i_prog = headers.index("PROGRAMME")
        i_prio = headers.index("PRIORITY")
        i_fund = headers.index("FUND")
        i_eu = headers.index("EU_CONTRIBUTION")
        i_end = headers.index("EXPECTED OR ACTUAL DATE OF COMPLETION OF OPERATION")
    except ValueError:
        return out
    for row in rows[1:]:
        if not row or len(row) <= max(i_op, i_name):
            continue
        year = _to_year(row[i_start], datemode)
        if not year or year < min_year:
            continue
        name = str(row[i_name] or "").strip()
        op_id = row[i_op]
        if not name or not op_id:
            continue
        out.append({
            "operation_id": str(op_id).split(".")[0],
            "name": name,
            "start_year": year,
            "end_year": _to_year(row[i_end], datemode),
            "total_cost": row[i_cost] if isinstance(row[i_cost], float)
            else None,
            "eu_contribution": row[i_eu] if isinstance(row[i_eu], float)
            else None,
            "beneficiary": str(row[i_ben] or "").strip() or None,
            "beneficiary_vat": (str(row[i_ben_id]).split(".")[0]
                                if row[i_ben_id] not in (None, "") else None),
            "contractors": [c.strip() for c in
                            str(row[i_contractor] or "").split("|") if
                            c.strip()],
            "programme": str(row[i_prog] or "").strip() or None,
            "priority": str(row[i_prio] or "").strip() or None,
            "fund": str(row[i_fund] or "").strip() or None,
        })
    return out


class EspaAdapter:
    SOURCE = SOURCE

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        from backend.config import get_settings

        min_year = getattr(get_settings(), "espa_min_start_year", 2026)
        async with httpx.AsyncClient(timeout=120, follow_redirects=True,
                                     headers=HEADERS) as client:
            page = await client.get(PAGE_URL)
            page.raise_for_status()
            candidates = _XLS_RX.findall(page.text or "")
            if not candidates:
                return []
            # νεότερο: ταξινόμηση κατά (έτος, μήνας) στο filename
            newest = max(candidates, key=lambda t: (int(t[0]), int(t[1])))
            url = (f"https://www.espa.gr/el/Documents/"
                   f"List_of_Operations_{newest[0]}_{newest[1]}.xls")
            xls = await client.get(url)
            xls.raise_for_status()
        return self._parse_bytes(xls.content, min_year)

    @staticmethod
    def _parse_bytes(content: bytes, min_year: int) -> list[dict[str, Any]]:
        import gc

        try:
            import xlrd

            wb = xlrd.open_workbook(file_contents=content, on_demand=True)
            sh = wb.sheet_by_index(0)
            rows = [tuple(sh.row_values(i)) for i in range(sh.nrows)]
            datemode = wb.datemode
        except Exception:  # noqa: BLE001
            return []
        finally:
            gc.collect()
        return parse_espa_rows(rows, min_year=min_year, datemode=datemode)

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        name = str(raw.get("name") or "").strip()
        op_id = str(raw.get("operation_id") or "").strip()
        if len(name) < 5 or not op_id:
            return None
        contractors = raw.get("contractors") or []
        return {
            "source_id": f"espa-{op_id}",
            "source_url": PAGE_URL,
            "mis": op_id,
            "title": name[:300],
            "signal_type": "funding_program",
            "stage": "awarded" if contractors else "planning",
            "authority": (raw.get("beneficiary") or "ΕΣΠΑ")[:200],
            "beneficiary_vat": raw.get("beneficiary_vat"),
            "contractors": contractors[:10],
            "budget_eur": raw.get("total_cost"),
            "eu_contribution_eur": raw.get("eu_contribution"),
            "fund": raw.get("fund"),
            "programme": raw.get("programme"),
            "observed_at": now_utc(),
            "raw": {"start_year": raw.get("start_year"),
                    "end_year": raw.get("end_year"),
                    "priority": (raw.get("priority") or "")[:200]},
        }


from backend.core.investsense.sources import register  # noqa: E402

register(EspaAdapter())
