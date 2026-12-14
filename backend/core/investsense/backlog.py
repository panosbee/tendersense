"""Contract Backlog Intelligence (V2 §26) — ανεκτέλεστο vs εκτελεστική ικανότητα.

Proxy: αναθέσεις ΔΙΑΥΓΕΙΑΣ 24μήνου (δεν έχουμε πληρωμές/εκτέλεση) vs ετήσια
έσοδα ΓΕΜΗ + εγγυήσεις. Deterministic, με ρητό disclaimer — evidence-first.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

WINDOW_MONTHS = 24

DISCLAIMER = ("Εκτίμηση βάσει αναθέσεων ΔΙΑΥΓΕΙΑΣ 24μήνου — ΔΕΝ περιλαμβάνει "
              "εκτελεσθείσες εργασίες, πληρωμές ή υπογεγραμμένες εκκρεμείς "
              "συμβάσεις εκτός ΔΙΑΥΓΕΙΑΣ.")


def backlog_level(total_eur: float, revenue: float | None) -> dict[str, Any]:
    """Καθαρή συνάρτηση: επίπεδο επιβάρυνσης εκτέλεσης (testable)."""
    if not revenue or revenue <= 0:
        return {"level": "unknown", "ratio": None,
                "label": "Χωρίς οικονομικά έσοδα — δεν υπολογίζεται ένταση."}
    ratio = total_eur / revenue
    if ratio >= 4:
        return {"level": "high", "ratio": round(ratio, 2),
                "label": f"Υψηλή επιβάρυνση εκτέλεσης (ανεκτέλεστο ≈ {ratio:.1f}× έσοδα)"}
    if ratio >= 2:
        return {"level": "elevated", "ratio": round(ratio, 2),
                "label": f"Αυξημένο ανεκτέλεστο (≈ {ratio:.1f}× έσοδα)"}
    return {"level": "normal", "ratio": round(ratio, 2),
            "label": f"Φυσιολογικό ανεκτέλεστο (≈ {ratio:.1f}× έσοδα)"}


async def company_backlog(db: Any, key: str) -> dict[str, Any] | None:
    """Backlog εικόνα: αναθέσεις 24μήνου + έσοδα + εγγυήσεις. None αν λείπει."""
    from backend.core.investsense.companies import get_company

    doc = await get_company(db, key)
    if doc is None:
        return None
    afm = str(doc.get("contractor_afm") or "").strip()
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=30 * WINDOW_MONTHS)

    total = 0.0
    count = 0
    samples: list[dict[str, Any]] = []
    if len(afm) == 9:
        cursor = db["awards"].find(
            {"contractor_afm": afm, "issue_date": {"$gte": since}},
            {"subject": 1, "amount_eur": 1, "issue_date": 1,
             "organization_label": 1, "document_url": 1, "ada": 1}
        ).sort("issue_date", -1).limit(50)
        async for a in cursor:
            count += 1
            try:
                total += float(a.get("amount_eur") or 0)
            except (TypeError, ValueError):
                pass
            if len(samples) < 5:
                samples.append({
                    "title": (a.get("subject") or "")[:150],
                    "amount_eur": a.get("amount_eur"),
                    "date": a["issue_date"].isoformat()
                    if a.get("issue_date") else None,
                    "authority": a.get("organization_label"),
                    "url": a.get("document_url"),
                })

    revenue = None
    fin = None
    if len(afm) == 9:
        fin = await db["invest_financials"].find_one(
            {"afm": afm}, sort=[("year", -1)])
    if fin:
        revenue = ((fin.get("statements") or {}).get("income")
                   or {}).get("revenue")

    guarantee = None
    if len(afm) == 9:
        s = await db["invest_surety_opportunities"].find_one(
            {"contractor_afm": afm}, {"guarantee_eur": 1})
        if s:
            guarantee = s.get("guarantee_eur")

    level = backlog_level(total, revenue)
    return {
        "company": {"key": doc.get("key"), "name": doc.get("name"),
                    "afm": afm or None},
        "window_months": WINDOW_MONTHS,
        "awards_24m": {"count": count, "total_eur": round(total, 2)},
        "revenue_eur": revenue,
        "financials_year": (fin or {}).get("year"),
        "guarantee_eur": guarantee,
        "level": level["level"], "ratio": level["ratio"],
        "label": level["label"],
        "samples": samples,
        "disclaimer": DISCLAIMER,
    }
