"""InvestSense — Surety Bridge v1 (αναθέσεις → εγγυήσεις → opportunities).

**DETERMINISTIC** (τα δεδομένα είναι structured — μηδέν LLM εδώ):
ΔΙΑΥΓΕΙΑ αναθέσεις με ``contractor_name``/``contractor_afm``/``amount_eur``
→ εκτίμηση **εγγύησης καλής εκτέλεσης 5%** (ν.4412/2016 άρθρο 72) →
qualified surety opportunities ανά ανάδοχο.

**UNIVERSAL**: καμία λίστα, κανένα hardcoded όνομα. Οποιοσδήποτε ανάδοχος
προκύψει από τα δεδομένα. Το key είναι **συμβατό με το Company index**
(company_key) — ώστε το 360 να είναι 1 κλικ μακριά.

DISCLAIMER: εκτίμηση βάσει νόμου — ΔΕΝ αποτελεί ασφαλιστική προσφορά.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from backend.models.base import utcnow

SURETY_COLLECTION = "invest_surety_opportunities"

# Εγγύηση καλής εκτέλεσης — ν.4412/2016 άρθρο 72: 5% επί της αξίας (χωρίς ΦΠΑ).
GUARANTEE_RATE = 0.05

AWARD_DECISION_TYPES = [
    "ΑΝΑΘΕΣΗ ΕΡΓΩΝ / ΠΡΟΜΗΘΕΙΩΝ / ΥΠΗΡΕΣΙΩΝ / ΜΕΛΕΤΩΝ",
    "ΚΑΤΑΚΥΡΩΣΗ",
]

DISCLAIMER = ("Εκτίμηση εγγύησης βάσει ν.4412/2016 άρθρο 72 (5% καλής "
              "εκτέλεσης). ΔΕΝ αποτελεί ασφαλιστική προσφορά ή συμβουλή.")


def estimate_guarantee(amount: float | None,
                       *, rate: float = GUARANTEE_RATE) -> float | None:
    """5% επί της αξίας — deterministic, testable."""
    if not isinstance(amount, (int, float)) or amount <= 0:
        return None
    return round(float(amount) * rate, 2)


async def build_surety_opportunities(db: Any, *, min_amount: float = 300_000.0,
                                     limit: int = 2000) -> dict[str, int]:
    """Χτίζει opportunities από αναθέσεις ≥ min_amount — idempotent."""
    from backend.core.investsense.companies import company_key

    run_ts = utcnow()
    query = {
        "decision_type": {"$in": AWARD_DECISION_TYPES},
        "amount_eur": {"$gte": float(min_amount)},
        "contractor_name": {"$nin": [None, ""]},
    }
    cursor = db["awards"].find(query, {
        "ada": 1, "subject": 1, "amount_eur": 1, "issue_date": 1,
        "contractor_name": 1, "contractor_afm": 1, "organization_label": 1,
        "document_url": 1, "url": 1, "decision_type": 1,
    }).sort("issue_date", -1).limit(limit)

    per: dict[str, dict[str, Any]] = {}
    stats = {"scanned": 0, "opportunities": 0}
    async for a in cursor:
        stats["scanned"] += 1
        name = str(a.get("contractor_name") or "").strip()
        afm = str(a.get("contractor_afm") or "").strip() or None
        key = company_key(name) or (f"afm:{afm}" if afm else None)
        if not key:
            continue
        amount = a.get("amount_eur")
        guarantee = estimate_guarantee(amount)
        if guarantee is None:
            continue
        date = a.get("issue_date")
        date_iso = date.isoformat() if isinstance(date, datetime) else None
        o = per.setdefault(key, {
            "key": key, "contractor": name, "contractor_afm": afm,
            "contracts": [], "total_eur": 0.0, "guarantee_eur": 0.0,
            "authorities": [], "first_seen": date_iso, "last_seen": date_iso,
        })
        if len(o["contracts"]) < 50:
            o["contracts"].append({
                "ada": a.get("ada"),
                "title": (a.get("subject") or "")[:200],
                "amount_eur": amount,
                "guarantee_eur": guarantee,
                "date": date_iso,
                "decision_type": a.get("decision_type"),
                "organization": a.get("organization_label"),
                "url": a.get("document_url") or a.get("url"),
            })
        o["total_eur"] = round(o["total_eur"] + float(amount), 2)
        o["guarantee_eur"] = round(o["guarantee_eur"] + guarantee, 2)
        org = a.get("organization_label")
        if org and org not in o["authorities"]:
            o["authorities"].append(org)
        if date_iso:
            if not o["first_seen"] or date_iso < o["first_seen"]:
                o["first_seen"] = date_iso
            if not o["last_seen"] or date_iso > o["last_seen"]:
                o["last_seen"] = date_iso

    for key, o in per.items():
        o["contracts_count"] = len(o["contracts"])
        o["authorities"] = o["authorities"][:8]
        o["contracts"] = sorted(o["contracts"],
                                key=lambda c: c.get("date") or "", reverse=True)
        o["built_at"] = run_ts
        o["disclaimer"] = DISCLAIMER
        await db[SURETY_COLLECTION].update_one(
            {"key": key}, {"$set": o}, upsert=True)
        stats["opportunities"] += 1

    try:
        await db[SURETY_COLLECTION].delete_many(
            {"key": {"$nin": list(per.keys())}})
    except Exception:  # noqa: BLE001 — το rebuild ποτέ δεν σπάει
        pass
    return stats


async def list_surety(db: Any, *, q: str = "", limit: int = 50
                      ) -> list[dict[str, Any]]:
    import re as _re

    from backend.utils.greek_text import normalize

    query: dict[str, Any] = {}
    if q.strip():
        query = {"key": {"$regex": _re.escape(normalize(q))}}
    cursor = db[SURETY_COLLECTION].find(
        query, {"contracts": 0, "built_at": 0}).sort(
        "guarantee_eur", -1).limit(min(max(1, limit), 200))
    return [doc async for doc in cursor]


async def get_surety(db: Any, key: str) -> dict[str, Any] | None:
    from backend.utils.greek_text import normalize

    k = normalize(key or "")
    if not k:
        return None
    return await db[SURETY_COLLECTION].find_one({"key": k})
