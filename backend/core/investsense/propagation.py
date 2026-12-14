"""Shock Propagation & Hidden Concentration (Φάση Γ #2 — Aladdin DNA!).

«Shock → Links → Impact!» πάνω στο awards graph (contractor ↔ authority) των
15.893 συμβάσεων ΔΙΑΥΓΕΙΑΣ. Deterministic aggregations — evidence-first.

1. hidden_concentration: «ΠΛΑΙΣΙΟ = 28 φορείς», «ο φορέας Ψ εξαρτάται 80%!»
2. propagate_shock: shock σε ανάδοχο → επηρεασμένοι φορείς + € at risk!
ΙΔΙΟΣ ΜΗΧΑΝΙΣΜΟΣ για TenderSense (φορείς/αγορές) και InvestSense (suppliers!)
"""
from __future__ import annotations

from typing import Any

MIN_AUTHORITIES = 3  # «μονόδρομος» = 3+ φορείς
DISCLAIMER = ("Αναθέσεις ΔΙΑΥΓΕΙΑΣ — εκτίμηση εξάρτησης, όχι αξιολόγηση "
              "ποιότητας. Καλύπτονται οι καταχωρημένες συμβάσεις.")


GRAPH_DISCLAIMER = ("Αθροίσματα συμβάσεων ΚΗΜΔΗΣ (πλήρες μητρώο) — "
                    "εκτίμηση έκθεσης, όχι αξιολόγηση φερεγγυότητας.")


async def propagate_shock_graph(db: Any, vat: str, *,
                                limit: int = 15) -> dict[str, Any] | None:
    """Shock σε εταιρεία (ΑΦΜ) → φορείς-πελάτες + € έκθεση — ΚΗΜΔΗΣ graph.

    ΑΝΤΙΚΑΘΙΣΤΑ το awards-based (live: Διαύγεια έδειχνε 6/€915K για BYTE
    ενώ ο γράφος 246/€271M — δύο αφηγήσεις = ΑΠΑΓΟΡΕΥΤΙΚΟ!).
    """
    mc = await db["market_companies"].find_one(
        {"vat": vat},
        {"name": 1, "n_contracts": 1, "total_eur": 1, "n_orgs": 1})
    if not mc:
        return None
    name = str(mc.get("name") or vat)
    impacted: list[dict[str, Any]] = []
    async for e in db["market_graph_edges"].find(
            {"src_key": vat, "relation": "AWARDED_TO"},
            {"dst_label": 1, "dst_key": 1, "total_eur": 1,
             "n_contracts": 1}).sort("total_eur", -1).limit(limit):
        amt = float(e.get("total_eur") or 0)
        impacted.append({
            "authority_id": str(e.get("dst_key")),
            "authority": str(e.get("dst_label") or ""),
            "total_eur": round(amt, 2),
            "contracts": e.get("n_contracts"),
            "severity": ("high" if amt >= 1_000_000
                         else "medium" if amt >= 100_000 else "low"),
        })
    if not impacted:
        return None
    total = float(mc.get("total_eur") or 0.0)
    n_orgs = int(mc.get("n_orgs") or len(impacted))
    return {
        "contractor": name,
        "impacted_authorities": impacted,
        "authorities_count": n_orgs,
        "total_at_risk_eur": round(total, 2),
        "summary": (f"Η «{name[:60]}» εξυπηρετεί {n_orgs} φορείς με "
                    f"€{total:,.0f} συμβάσεις ΚΗΜΔΗΣ — ένα shock τη "
                    "μεταδίδει σε όλους!"),
        "source": "kimdis_graph",
        "disclaimer": GRAPH_DISCLAIMER,
    }


def _contractor_pipeline(limit: int) -> list[dict[str, Any]]:
    """Pure-ish: aggregation για top ανάδοχους × φορείς."""
    return [
        {"$match": {"organization_id": {"$ne": None},
                    "contractor_name": {"$nin": [None, ""]}}},
        {"$group": {"_id": {"c": "$contractor_name", "o": "$organization_id"},
                    "total": {"$sum": "$amount_eur"}}},
        {"$group": {"_id": "$_id.c", "authorities": {"$sum": 1},
                    "total_eur": {"$sum": "$total"}}},
        {"$match": {"authorities": {"$gte": MIN_AUTHORITIES}}},
        {"$sort": {"authorities": -1, "total_eur": -1}},
        {"$limit": limit},
    ]


def _authority_pipeline(min_contracts: int, limit: int) -> list[dict[str, Any]]:
    """Pure-ish: φορείς με εξάρτηση (top share)."""
    return [
        {"$match": {"organization_id": {"$ne": None},
                    "contractor_name": {"$nin": [None, ""]}}},
        {"$group": {"_id": {"o": "$organization_id", "c": "$contractor_name"},
                    "total": {"$sum": "$amount_eur"},
                    "n": {"$sum": 1}}},
        {"$group": {"_id": "$_id.o",
                    "contractors": {"$sum": 1},
                    "total_eur": {"$sum": "$total"},
                    "top_eur": {"$max": "$total"}}},
        {"$match": {"contractors": {"$gte": 2}}},
        {"$addFields": {"top_share": {"$cond": [
            {"$gt": ["$total_eur", 0]},
            {"$divide": ["$top_eur", "$total_eur"]}, 0]}}},
        {"$match": {"top_share": {"$gte": 0.6}}},
        {"$sort": {"top_share": -1, "total_eur": -1}},
        {"$limit": limit},
    ]


async def hidden_concentration(db: Any, *, limit: int = 12) -> dict[str, Any]:
    """ΤΑ κρυμμένα μονοπώλια: ανάδοχοι-μονόδρομοι + εξαρτημένοι φορείς."""
    contractors: list[dict[str, Any]] = []
    async for d in db["awards"].aggregate(_contractor_pipeline(limit)):
        contractors.append({
            "contractor": d["_id"], "authorities": d["authorities"],
            "total_eur": round(float(d.get("total_eur") or 0), 2),
            "label": (f"εξυπηρετεί {d['authorities']} φορείς με "
                      f"€{float(d.get('total_eur') or 0):,.0f}"),
        })
    dependent: list[dict[str, Any]] = []
    async for d in db["awards"].aggregate(_authority_pipeline(2, limit)):
        dependent.append({
            "authority_id": str(d["_id"]),
            "contractors": d.get("contractors"),
            "total_eur": round(float(d.get("total_eur") or 0), 2),
            "top_share": round(float(d.get("top_share") or 0), 2),
            "label": (f"ο μεγαλύτερος ανάδοχος ≈ "
                      f"{round(float(d.get('top_share') or 0) * 100)}% των €!"),
        })
    return {
        "contractor_hubs": contractors,
        "dependent_authorities": dependent,
        "method": f"awards graph · μονόδρομος = ≥{MIN_AUTHORITIES} φορείς!",
        "disclaimer": DISCLAIMER,
    }


async def propagate_shock(db: Any, contractor: str, *,
                          limit: int = 15) -> dict[str, Any] | None:
    """Shock σε ανάδοχο → επηρεασμένοι φορείς + € at risk (fuzzy name!)."""
    import re as _re

    nm = str(contractor or "").strip()
    if len(nm) < 3:
        return None
    rx = {"$regex": _re.escape(nm), "$options": "i"}
    pipeline = [
        {"$match": {"contractor_name": rx,
                    "organization_id": {"$ne": None}}},
        {"$group": {"_id": "$organization_id",
                    "total_eur": {"$sum": "$amount_eur"},
                    "n": {"$sum": 1}}},
        {"$sort": {"total_eur": -1}},
        {"$limit": limit},
    ]
    impacted: list[dict[str, Any]] = []
    total = 0.0
    async for d in db["awards"].aggregate(pipeline):
        amt = float(d.get("total_eur") or 0)
        total += amt
        impacted.append({"authority_id": str(d["_id"]), "total_eur": round(amt, 2),
                         "contracts": d.get("n"),
                         "severity": ("high" if amt >= 1_000_000
                                      else "medium" if amt >= 100_000
                                      else "low")})
    if not impacted:
        return None
    return {
        "contractor": nm,
        "impacted_authorities": impacted,
        "authorities_count": len(impacted),
        "total_at_risk_eur": round(total, 2),
        "summary": (f"Ο ανάδοχος «{nm[:60]}» έχει {len(impacted)} φορείς-πελάτες "
                    f"με €{total:,.0f} συμβάσεις — ένα shock τον μεταδίδει σε "
                    f"όλους!"),
        "next_hops": ("Επόμενοι κόμβοι (yπεργολάβοι/κοινοπραξίες) = v2 — δεν "
                      "υπάρχουν επαρκή δεδομένα υπεργολαβιών ακόμα."),
        "disclaimer": DISCLAIMER,
    }
