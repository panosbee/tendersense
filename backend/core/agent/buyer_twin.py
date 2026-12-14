"""Buyer Twin — ο ψηφιακός δίδυμος ΤΟΥ ΦΟΡΕΑ (buyer) μιας ευκαιρίας.

Σύνθεση από τα BI views: πληρωμές, ακυρώσεις, σερί κατόχων, περιοδικότητα,
συμβάσεις. Ό,τι δεν υπάρχει → null με σήμανση — ποτέ εφεύρεση.
"""
from __future__ import annotations

from typing import Any

from backend.db.mongo import get_db

RECURRING = "bi_recurring_procurements"
INCUMBENCY = "bi_incumbency"
PAYMENTS = "bi_payment_behavior"
EXPIRIES = "bi_contract_expiries"


def _safe_int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _safe_float(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


async def build_buyer_twin(*, org_key: str | None, organization_name: str | None) -> dict[str, Any]:
    """Buyer Twin για έναν φορέα — κάθε νούμερο με n και πηγή."""
    db = get_db()
    out: dict[str, Any] = {"organization": organization_name, "organization_key": org_key}

    payments = None
    if org_key:
        payments = await db[PAYMENTS].find_one({"organization_key": org_key})
    out["payments"] = (
        {
            "median_days": payments.get("median_days"),
            "within_60_pct": payments.get("within_60_pct"),
            "n": _safe_int(payments.get("payments_count")),
            "basis": "Πληρωμές οφειλετών ΚΗΜΔΗΣ",
        }
        if payments else
        {"median_days": None, "within_60_pct": None, "n": None, "basis": "δεν υπάρχουν δεδομένα πληρωμών"}
    )

    recurring = None
    if org_key:
        recurring = await db[RECURRING].find_one({"organization_key": org_key}, sort=[("appearances", -1)])
    out["recurring"] = (
        {
            "families": _safe_int(recurring.get("appearances")),
            "pattern_type": recurring.get("pattern_type"),
            "n": _safe_int(recurring.get("appearances")),
            "basis": "περιοδικές προμήθειες ΚΗΜΔΗΣ",
        }
        if recurring else
        {"families": None, "pattern_type": None, "n": None, "basis": "δεν εντοπίστηκε περιοδικότητα"}
    )

    incumbent = None
    if org_key:
        incumbent = await db[INCUMBENCY].find_one({"organization_key": org_key}, sort=[("score", -1)])
    out["incumbency"] = (
        {
            "dominant_holder": incumbent.get("holder_name"),
            "streak": incumbent.get("current_streak"),
            "n": _safe_int(incumbent.get("years_observed")),
            "basis": "σειρές κατόχων σε συμβάσεις",
        }
        if incumbent else
        {"dominant_holder": None, "streak": None, "n": None, "basis": "δεν εντοπίστηκε κυρίαρχος κάτοχος"}
    )

    # Ακυρώσεις: kimdis notices με cancelled flag για τον οργανισμό
    cancellations = None
    total_notices = None
    if organization_name:
        import re

        name_q = {"$regex": re.escape(organization_name), "$options": "i"}
        total_notices = await db.kimdis_notices.count_documents({"organization_name": name_q})
        if total_notices:
            cancelled = await db.kimdis_notices.count_documents({"organization_name": name_q, "cancelled": True})
            cancellations = {"count": cancelled, "total": total_notices}
    out["cancellations"] = (
        {
            "cancelled": cancellations["count"],
            "total_notices": cancellations["total"],
            "n": cancellations["total"],
            "basis": "ακυρωμένες προκηρύξεις / σύνολο (ΚΗΜΔΗΣ)",
        }
        if cancellations else
        {"cancelled": None, "total_notices": None, "n": None, "basis": "δεν εντοπίστηκαν προκηρύξεις του φορέα"}
    )

    # Λήξεις συμβάσεων σε εξέλιξη
    expiring = []
    if organization_name:
        import re

        cursor = db[EXPIRIES].find(
            {"organization_name": {"$regex": re.escape(organization_name), "$options": "i"}},
            {"computed_expiry": 1, "title": 1, "adam": 1},
        ).sort("computed_expiry", 1).limit(5)
        async for d in cursor:
            expiring.append({
                "adam": d.get("adam"),
                "title": d.get("title"),
                "expires_at": d.get("computed_expiry"),
            })
    out["contracts_expiring"] = {
        "items": expiring,
        "n": len(expiring),
        "basis": "συμβάσεις σε φάση λήξης (ΚΗΜΔΗΣ)",
    }

    return out
