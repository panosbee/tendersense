"""Graph Genesis — deterministic VAT → company node → first graph insights.

No LLM is used to invent the company or its CPVs. GEMI/market data and the
existing public graph provide the seed; the UI asks the human to verify.
"""
from __future__ import annotations

from typing import Any

from backend.core.graph.query import current_filter
from backend.core.graph.schema import EDGE_COLLECTION, company_node


def _vat(value: Any) -> str:
    from backend.core.company_bi.vat_flow import normalize_vat

    return normalize_vat(str(value or ""))


async def genesis_for_vat(
    db: Any, vat: str, *, org_id: Any = None,
) -> dict[str, Any]:
    vat = _vat(vat)
    if not vat or len(vat) != 9 or not vat.isdigit():
        return {"ok": False, "error": "invalid_vat"}

    company = await db["market_companies"].find_one(
        {"vat": vat},
        {"name": 1, "cpv2": 1, "cpv2_name": 1, "gemi": 1,
         "n_contracts": 1, "n_orgs": 1, "total_eur": 1},
    )
    gemi: dict[str, Any] = {}
    name = (company or {}).get("name")
    if company:
        gemi = company.get("gemi") or {}
    if not company:
        from backend.core.investsense import gemi as gemi_client

        raw = await gemi_client.get_company_by_afm(vat)
        if raw:
            gemi = gemi_client.normalize_company(raw)
            name = gemi.get("name")
    if not name:
        card = await db["company_cards"].find_one(
            {"afm": vat}, {"name": 1, "name_el": 1})
        name = (card or {}).get("name_el") or (card or {}).get("name")
    if not name:
        return {"ok": False, "error": "not_found", "vat": vat}

    node = company_node(vat)
    if not node:
        return {"ok": False, "error": "invalid_company_node", "vat": vat}

    base = current_filter(org_id=org_id)
    rows = await db[EDGE_COLLECTION].find(
        {"$and": [base, {"$or": [{"src": node}, {"dst": node}]}]}
    ).limit(3000).to_list(3000)

    authorities: set[str] = set()
    companies: set[str] = set()
    cpvs: set[str] = set()
    connected_edges = 0
    for row in rows:
        src = str(row.get("src") or "")
        dst = str(row.get("dst") or "")
        for endpoint in (src, dst):
            if endpoint.startswith("authority:"):
                authorities.add(endpoint.split(":", 1)[1])
            elif endpoint.startswith("company:") and endpoint != node:
                companies.add(endpoint.split(":", 1)[1])
            elif endpoint.startswith("cpv:"):
                cpvs.add(endpoint.split(":", 1)[1])
        if src == node or dst == node:
            connected_edges += 1

    cpv2 = str((company or {}).get("cpv2") or "").strip()
    cpv_candidates = sorted(cpvs)
    if cpv2 and cpv2 not in cpv_candidates:
        cpv_candidates.insert(0, cpv2)
    cpv_candidates = cpv_candidates[:12]
    kad = [str(k) for k in ((gemi or {}).get("kad") or []) if k][:12]

    insights = [
        {"label": "ΓΕΜΗ", "value": "Ενεργή εταιρεία" if gemi else "Δεν βρέθηκε ΓΕΜΗ"},
        {"label": "ΚΑΔ", "value": str(len(kad)) + " κωδικοί" if kad else "—"},
        {"label": "CPV candidates", "value": ", ".join(cpv_candidates[:5]) or "—"},
        {"label": "Δημόσιες σχέσεις", "value": str(connected_edges)},
        {"label": "Φορείς", "value": str(len(authorities))},
        {"label": "Συνδεδεμένες εταιρείες", "value": str(len(companies))},
    ]
    return {
        "ok": True,
        "vat": vat,
        "name": str(name)[:160],
        "node": node,
        "gemi": {
            "ar_gemi": (gemi or {}).get("ar_gemi"),
            "status": (gemi or {}).get("status"),
            "city": (gemi or {}).get("city"),
            "kad": kad,
        },
        "cpv_candidates": cpv_candidates,
        "counts": {
            "edges": connected_edges,
            "authorities": len(authorities),
            "companies": len(companies),
            "cpvs": len(cpvs),
        },
        "top_authorities": sorted(authorities)[:8],
        "insights": insights,
        "source": "gemi+public_graph",
        "note": ("Οι CPV είναι candidates από το ΓΕΜΗ/το δημόσιο ιστορικό· "
                 "η τελική αντιστοίχιση επικυρώνεται από τον χρήστη."),
    }
