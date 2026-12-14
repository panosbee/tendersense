"""InvestSense — EPRM/ΗΠΜ adapter (ΑΕΠΟ αποφάσεις, δημόσιο API).

Πηγή: **api.eprm.ypen.gr/v1/license-decisions** (δημόσιο, χωρίς auth!) —
~67.000 αποφάσεις έγκρισης/ανανέωσης περιβαλλοντικών όρων. Κάθε εγγραφή:
ΑΔΑ (doc_ada — γέφυρα με Διαύγεια/graph!), πρωτόκολλο, αρχή έκδοσης
(license_authority), τύπος (aepo_renewal...), έκδοση/δημοσίευση,
diavgeia_doc_url (PDF).

Είναι το πιο «early» σήμα ωρίμανσης έργου: η ΑΕΠΟ προηγείται της
δημοπράτησης — pre-investment intelligence (sources.txt: «εξαιρετικά
ισχυρό pre-investment / project maturity signal»).
"""
from __future__ import annotations

from typing import Any

import httpx

from backend.core.investsense.sources.base import parse_iso_datetime

SOURCE = "eprm"
API = "https://api.eprm.ypen.gr/v1/license-decisions"
HEADERS = {"User-Agent": "TenderSenseBot/1.0 (+investsense)",
           "Accept": "application/json"}

_TYPE_LABELS = {
    "AEPO_CREATION": "Νέα ΑΕΠΟ",
    "AEPO_ESSENTIAL_MODIFICATION": "Ουσιώδης τροποποίηση ΑΕΠΟ",
    "AEPO_NON_ESSENTIAL_MODIFICATION": "Μη ουσιώδης τροποποίηση ΑΕΠΟ",
    "AEPO_RENEWAL": "Ανανέωση ΑΕΠΟ",
    "MPE": "ΜΠΕ",
}


def _type_label(itype: str) -> str:
    key = (itype or "").upper()
    if key in _TYPE_LABELS:
        return _TYPE_LABELS[key]
    return (itype.replace("aepo_", "ΑΕΠΟ ")
            .replace("AEPO_", "ΑΕΠΟ ").replace("_", " ")
            .strip().capitalize() or "ΑΕΠΟ")


def _parse_dt(value: Any):
    if not value:
        return None
    return parse_iso_datetime(str(value).replace(" ", "T"))


class EprmAdapter:
    SOURCE = SOURCE

    async def fetch(self, *, page_size: int = 100,
                    max_pages: int = 1) -> list[dict[str, Any]]:
        import warnings

        pages = max(1, min(5, max_pages))
        size = min(50, max(5, page_size // pages))
        rows: list[dict[str, Any]] = []
        # verify=False: το api.eprm.ypen.gr έχει ΕΛΛΙΠΕΣ TLS chain (missing
        # intermediate — επιβεβαιωμένο με curl χωρίς -k: SSL error). Τα
        # δεδομένα είναι δημόσια (ΑΕΠΟ) — αποδεκτό ρίσκο, τεκμηριωμένο.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                         headers=HEADERS,
                                         verify=False) as client:
                for page in range(1, pages + 1):
                    try:
                        resp = await client.get(API, params={
                            "page[number]": page,
                            "page[size]": size,
                            "sort": "-published_at",
                        })
                        resp.raise_for_status()
                        data = resp.json()
                    except Exception:  # noqa: BLE001 — μία σελίδα δεν ρίχνει τις άλλες
                        continue
                    for item in data.get("data") or []:
                        rows.append(item)
        return rows

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        item_id = raw.get("id")
        if item_id is None:
            return None
        itype = str(raw.get("type") or "").strip()
        label = _type_label(itype)
        authority = (raw.get("license_authority") or {}).get("name") or ""
        app_name = str(raw.get("application_name") or "").strip()
        protocol = str(raw.get("doc_protocol") or "").strip()
        ada = str(raw.get("doc_ada") or "").strip() or None
        title_parts = [label]
        if app_name:
            title_parts.append(app_name)
        elif protocol:
            title_parts.append(f"πρωτ. {protocol}")
        if authority:
            title_parts.append(f"— {authority}")
        title = " ".join(title_parts)
        url = (str(raw.get("diavgeia_doc_url") or "").strip()
               or "https://eprm.ypen.gr/search")
        return {
            "source_id": f"eprm-{item_id}",
            "source_url": url,
            "ada": ada,
            "doc_protocol": protocol or None,
            "title": title[:300],
            "signal_type": "environmental_permit",
            "stage": "planning",
            "authority": authority[:200] or "ΥΠΕΝ — ΗΠΜ",
            "permit_type": itype or None,
            "outcome": raw.get("outcome"),
            "budget_eur": None,
            "observed_at": _parse_dt(raw.get("published_at")
                                     or raw.get("issued_at")),
            "raw": {"kind": "eprm_license_decision",
                    "issued_at": raw.get("issued_at")},
        }


from backend.core.investsense.sources import register  # noqa: E402

register(EprmAdapter())
