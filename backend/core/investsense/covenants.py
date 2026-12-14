"""Capital Structure & Covenants (V2 §18-22, Phase C).

Ο advisor καταχωρεί τα covenants του δανείου (lender/τύπος/όριο) και το
σύστημα κάνει **auto-valuation από τα cached financials ΓΕΜΗ** (invest_financials):
- Net Debt/EBITDA (max) · Debt/Equity (max) · Interest Coverage (min) ·
  Current Ratio (min) · custom (manual value)
- Status: **ok / at_risk (headroom <10%) / breach / no_data** — deterministic.
- **Stress §20**: «αν EBITDA -20% → Net Debt/EBITDA = X» → breach check.
ΚΑΝΕΝΑ LLM. Human decision πάντα (disclaimer).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

COVENANTS_COLLECTION = "invest_covenants"

DISCLAIMER = ("Auto-valuation από τα δημοσιευμένα οικονομικά (ΓΕΜΗ) — ΔΕΝ "
              "αντικαθιστά τους όρους της δανειακής σύμβασης. Επιβεβαίωση με "
              "τα επίσημα test certificates.")

COVENANT_TYPES: dict[str, dict[str, Any]] = {
    "net_debt_ebitda": {"label": "Net Debt / EBITDA", "direction": "max",
                        "unit": "x"},
    "debt_equity": {"label": "Debt / Equity", "direction": "max", "unit": "x"},
    "interest_coverage": {"label": "Interest Coverage (EBIT/Τόκοι)",
                          "direction": "min", "unit": "x"},
    "current_ratio": {"label": "Current Ratio", "direction": "min", "unit": ""},
    "net_margin": {"label": "Καθαρό Περιθώριο", "direction": "min",
                   "unit": "%"},
    "custom": {"label": "Custom (manual value)", "direction": "max",
               "unit": ""},
}


def covenant_status(actual: Any, limit: Any,
                    direction: str = "max") -> str:
    """ok / at_risk (headroom <10%) / breach / no_data — καθαρή, testable."""
    if actual is None or limit is None:
        return "no_data"
    try:
        a, l = float(actual), float(limit)
    except (TypeError, ValueError):
        return "no_data"
    if direction == "max":
        if a > l:
            return "breach"
        if a > l * 0.9:
            return "at_risk"
        return "ok"
    if a < l:
        return "breach"
    if a < l * 1.1:
        return "at_risk"
    return "ok"


def ratio_value(fin: dict[str, Any], cov_type: str) -> float | None:
    """Actual τιμή από τα cached financials (ratios dict → value)."""
    ratios = fin.get("ratios") or {}
    return ((ratios.get(cov_type) or {}).get("value")
            if isinstance(ratios.get(cov_type), dict) else None)


def stress_net_debt_ebitda(fin: dict[str, Any], *,
                           ebitda_delta: float = -0.20
                           ) -> dict[str, Any] | None:
    """Stress §20: EBITDA×(1+delta) → Net Debt/EBITDA (deterministic)."""
    st = fin.get("statements") or {}
    inc = st.get("income") or {}
    bal = st.get("balance") or {}
    try:
        total_debt = float(bal.get("total_debt"))
        cash = float(bal.get("cash") or 0.0)
        ebitda = float(inc.get("ebitda"))
    except (TypeError, ValueError):
        return None
    if ebitda <= 0:
        return None
    net_debt = total_debt - cash
    ebitda2 = ebitda * (1.0 + ebitda_delta)
    if ebitda2 <= 0:
        return {"ebitda_delta_pct": int(ebitda_delta * 100),
                "net_debt_ebitda": None, "note": "EBITDA → 0 ή αρνητικό"}
    return {
        "ebitda_delta_pct": int(ebitda_delta * 100),
        "net_debt_eur": round(net_debt, 2),
        "ebitda_stressed_eur": round(ebitda2, 2),
        "net_debt_ebitda": round(net_debt / ebitda2, 2),
    }


async def company_covenants(db: Any, org_id: Any, *,
                            company_key: str | None = None,
                            afm: str | None = None) -> dict[str, Any]:
    """Covenants + auto-valuation + stress. org-scoped."""
    # $or (ΟΧΙ elif!): live bug — το ΑΡΙΟΝΑ covenant έχει company_key=None
    # + afm=099731160, το endpoint περνά ΚΑΙ τα δύο → το elif αγνοούσε το
    # afm → «Χρέος & Covenants» ΑΔΕΙΟ ΕΝΩ ΥΠΗΡΧΕ!
    q: dict[str, Any] = {"org_id": org_id}
    ors: list[dict[str, Any]] = []
    if company_key:
        ors.append({"company_key": company_key})
    if afm:
        ors.append({"afm": afm})
    if not ors:
        return {"covenants": [], "count": 0, "disclaimer": DISCLAIMER}
    q["$or"] = ors

    fin = None
    if afm and len(str(afm).strip()) == 9:
        fin = await db["invest_financials"].find_one(
            {"afm": str(afm).strip()}, sort=[("year", -1)])

    items = []
    async for c in db[COVENANTS_COLLECTION].find(q).sort("created_at", -1):
        c.pop("_id", None)
        c["org_id"] = str(c.get("org_id") or "")  # ObjectId → str (serialization!)
        c_type = str(c.get("type") or "custom")
        meta = COVENANT_TYPES.get(c_type) or COVENANT_TYPES["custom"]
        actual = None
        if c_type == "custom":
            actual = c.get("actual_override")
        elif fin:
            actual = ratio_value(fin, c_type)
        status = covenant_status(actual, c.get("limit_value"),
                                 str(c.get("direction") or
                                     meta["direction"]))
        items.append({
            **c,
            "type_label": meta["label"],
            "actual_value": actual,
            "status": status,
            "financials_year": (fin or {}).get("year"),
        })

    out: dict[str, Any] = {
        "covenants": items,
        "count": len(items),
        "has_financials": bool(fin),
        "financials_year": (fin or {}).get("year"),
        "financials_source": (fin or {}).get("source"),
        "financials_as_of": (fin or {}).get("as_of"),
        "disclaimer": (
            "Auto-valuation από δημοσιευμένα financials (FinancialFilings.eu) — "
            "vendor extraction, όχι audited. Επιβεβαίωση με το source filing "
            "και τα επίσημα test certificates."
            if (fin or {}).get("source") == "financialreports" else DISCLAIMER
        ),
    }
    if fin:
        st = fin.get("statements") or {}
        inc = st.get("income") or {}
        bal = st.get("balance") or {}
        out["capital"] = {
            "equity_eur": bal.get("equity"),
            "total_debt_eur": bal.get("total_debt"),
            "cash_eur": bal.get("cash"),
            "ebitda_eur": inc.get("ebitda"),
            "net_debt_ebitda": ratio_value(fin, "net_debt_ebitda"),
            "debt_equity": ratio_value(fin, "debt_equity"),
            "interest_coverage": ratio_value(fin, "interest_coverage"),
            "current_ratio": ratio_value(fin, "current_ratio"),
        }
        stress = stress_net_debt_ebitda(fin)
        if stress:
            out["stress_ebitda_minus_20"] = stress
    return out


async def add_covenant(db: Any, org_id: Any, *, payload: dict[str, Any]
                       ) -> dict[str, Any]:
    """Καταχώρηση covenant (org-scoped)."""
    c_type = str(payload.get("type") or "custom")
    meta = COVENANT_TYPES.get(c_type) or COVENANT_TYPES["custom"]
    doc = {
        "org_id": org_id,
        "company_key": payload.get("company_key"),
        "company_name": (payload.get("company_name") or "")[:200] or None,
        "afm": (str(payload.get("afm") or "").strip() or None),
        "lender": (str(payload.get("lender") or "")[:120] or None),
        "type": c_type,
        "label": (str(payload.get("label") or "")[:160] or meta["label"]),
        "direction": str(payload.get("direction") or meta["direction"]),
        "limit_value": payload.get("limit_value"),
        "actual_override": payload.get("actual_override"),
        "testing_note": (str(payload.get("testing_note") or "")[:500] or None),
        "created_at": datetime.now(timezone.utc),
    }
    res = await db[COVENANTS_COLLECTION].insert_one(doc)
    doc["id"] = str(res.inserted_id)
    doc.pop("_id", None)
    doc["org_id"] = str(org_id)
    return doc
