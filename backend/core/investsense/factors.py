"""Factor-Based Risk (Φάση Γ #1) — «Risk = f(factors)!» (Aladdin DNA!).

ΔΕΝ λέμε «Risk = 72» — λέμε: «energy exposure 0.35 → shock +40% → κόστος +14%!»
Deterministic exposures από: B2G concepts (CPVs/sectors!) + awards + financials.
Shock model: ΟΙΚΟΝΟΜΙΚΗ λογική (share × shock = impact — όχι μυστήρια!).

Factors (v1):
  energy          — ένταση ενέργειας (data centers/έργα υψηλά!)
  cyber           — cyber exposure (IT/defense concepts!)
  government      — εξάρτηση από δημόσιο (awards vs έσοδα!)
  leverage        — μόχλευση (ΓΕΜΗ!)
  concentration   — συγκέντρωση (top-1 / σύνολο!)
Κάθε έξοδος με drivers + evidence (ΠΟΤΕ μαύρο κουτί!).
"""
from __future__ import annotations

from typing import Any

# Concept → energy intensity (share κόστους ενέργειας — λογικές εκτιμήσεις!)
ENERGY_BY_CONCEPT: dict[str, float] = {
    "data_center": 0.35, "waste": 0.15, "water_infra": 0.18,
    "roads": 0.20, "rail": 0.15, "buildings": 0.12, "catering": 0.12,
    "manufacturing": 0.25, "pv": 0.05, "wind": 0.05, "grid": 0.08,
    "servers": 0.20, "cybersecurity": 0.04, "software": 0.03,
    "cleaning": 0.06, "security_guards": 0.04, "medical_equipment": 0.05,
    "hospital_equipment": 0.06, "fleet": 0.22, "public_transport": 0.20,
}
# Concept → cyber exposure
CYBER_BY_CONCEPT: dict[str, float] = {
    "cybersecurity": 0.9, "soc": 0.9, "siem": 0.9, "identity": 0.8,
    "data_center": 0.7, "cloud": 0.7, "network": 0.6, "telephony": 0.6,
    "software": 0.6, "servers": 0.65, "digital_transformation": 0.55,
    "defense": 0.5, "surveillance": 0.5, "medical_equipment": 0.3,
}
_DEFAULT_ENERGY = 0.08  # baseline για άγνωστα concepts (υπηρεσίες!)
_DEFAULT_CYBER = 0.25

SHOCKS = {
    "energy": {"label": "Ενέργεια", "unit": "±%", "example": 0.4,
               "why": "κόστος ενέργειας × ένταση = % επιβάρυνση κόστους"},
    "government": {"label": "Δημόσια δαπάνη", "unit": "±%", "example": -0.2,
                   "why": "μεταβολή εσόδων × έκθεση στο δημόσιο"},
    "rates": {"label": "Επιτόκια (bps)", "unit": "bps", "example": 150,
              "why": "χρέος × μεταβολή = επιβάρυνση τόκων"},
    "cyber": {"label": "Cyber συμβάν", "unit": "0-1", "example": 0.5,
              "why": "πιθανότητα × έκθεση = επιχειρησιακό ρίσκο"},
}


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


async def company_factor_profile(db: Any, key: str) -> dict[str, Any] | None:
    """Exposures ανά factor + drivers (deterministic — evidence-first!)."""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.ontology import (load_concepts, resolve_text)

    doc = await get_company(db, key)
    if doc is None:
        return None

    # Concepts από signals τίτλους (ontology!)
    concepts_all = await load_concepts(db)
    codes: set[str] = set()
    signals = (doc.get("signals") or [])[:40]
    for s in signals:
        for c in await resolve_text(db, str(s.get("title") or ""), limit=3):
            codes.add(str(c.get("code") or ""))
    # + CPV από τα signals (awards έχουν cpv? — ό,τι υπάρχει!)
    for s in signals:
        cpv = str(s.get("cpv") or "")
        if cpv:
            from backend.core.investsense.ontology import concepts_for_cpv

            for c in concepts_for_cpv(concepts_all, cpv, limit=2):
                codes.add(str(c.get("code") or ""))
    # Concepts από CPVs + subjects των awards
    # (afm match ΑΝ υπάρχει — αλλιώς fallback στο όνομα: το index συχνά
    #  ΔΕΝ έχει afm!).
    afm = str(doc.get("contractor_afm") or doc.get("afm") or "").strip()
    from backend.core.investsense.ontology import concepts_for_cpv

    if len(afm) == 9:
        award_query: dict[str, Any] = {"contractor_afm": afm}
    else:
        import re as _re

        nm = str(doc.get("name") or "").strip()
        award_query = ({"contractor_name": {"$regex": _re.escape(nm[:40]),
                                            "$options": "i"}}
                       if len(nm) >= 6 else {"contractor_afm": afm})
    async for a in db["awards"].find(award_query,
                                     {"cpv": 1, "subject": 1}).limit(60):
        for c in concepts_for_cpv(concepts_all, a.get("cpv"), limit=2):
            codes.add(str(c.get("code") or ""))
        for c in await resolve_text(db, str(a.get("subject") or ""),
                                    limit=2):
            codes.add(str(c.get("code") or ""))

    codes.discard("")
    energy = max((ENERGY_BY_CONCEPT.get(c, _DEFAULT_ENERGY)
                  for c in codes), default=0.0)
    cyber = max((CYBER_BY_CONCEPT.get(c, _DEFAULT_CYBER)
                 for c in codes), default=0.0)

    # government dependency (awards vs financials revenue!)
    # ΠΡΟΣΟΧΗ: το doc ΔΕΝ έχει `amounts` — τα ποσά είναι στα signals[].budget_eur!
    amounts = [float(s.get("budget_eur")) for s in (doc.get("signals") or [])
               if isinstance(s.get("budget_eur"), (int, float))
               and s.get("budget_eur")]
    total_awards = (sum(amounts) if amounts
                    else float(doc.get("budget_eur") or 0.0))
    revenue = None
    if len(afm) == 9:
        fin = await db["invest_financials"].find_one(
            {"afm": afm}, sort=[("year", -1)])
        revenue = ((fin or {}).get("statements") or {}).get("income", {}).get("revenue") \
            if fin else None
    govt = _clamp(total_awards / revenue * 0.4) if (revenue and total_awards) else None

    # concentration (top-1 / σύνολο!)
    concentration = None
    if len(amounts) >= 3 and total_awards > 0:
        concentration = _clamp(max(amounts) / total_awards * 1.4)

    # leverage (ΓΕΜΗ flags μέσω risk_direction!)
    leverage = None
    try:
        from backend.core.investsense.risk_direction import \
            company_risk_direction

        rd = await company_risk_direction(db, key)
        flags = {f.get("code") for f in ((rd or {}).get("flags") or [])}
        if "negative_equity" in flags:
            leverage = 0.95
        elif "high_leverage" in flags:
            leverage = 0.8
        elif rd and rd.get("level") in ("stable", "improving"):
            leverage = 0.2
    except Exception:  # noqa: BLE001
        pass

    def _d(factor: str, value: float | None, why: str, ev: list[str]) -> dict[str, Any]:
        return {"factor": factor, "value": (round(value, 3)
                                            if value is not None else None),
                "why": why, "evidence": ev[:4]}

    drivers = [
        _d("energy", energy if codes else None,
           "ένταση ενέργειας από concepts/CPVs",
           [c for c in sorted(codes)][:6]),
        _d("cyber", cyber if codes else None,
           "cyber έκθεση από concepts",
           [c for c in sorted(codes) if c in CYBER_BY_CONCEPT][:6]),
        _d("government", govt,
           ("αναθέσεις δημοσίου vs έσοδα"
            if govt is not None else "χωρίς έσοδα ΓΕΜΗ — δεν υπολογίζεται"),
           [f"αναθέσεις: €{total_awards:,.0f}"] if total_awards else []),
        _d("concentration", concentration,
           "συγκέντρωση (μεγαλύτερη ανάθεση / σύνολο)",
           [f"top: €{max(amounts):,.0f} από €{total_awards:,.0f}"]
           if concentration is not None else []),
        _d("leverage", leverage, "μόχλευση (ΓΕΜΗ / risk direction)", []),
    ]
    computed = [d for d in drivers if d["value"] is not None]
    return {
        "company": {"key": doc.get("key"), "name": doc.get("name"),
                    "afm": afm or None},
        "exposures": {d["factor"]: d["value"] for d in computed},
        "drivers": drivers,
        "concepts": sorted(codes)[:12],
        "coverage": round(len(computed) / len(drivers), 2),
        "disclaimer": ("Εκτιμήσεις έκθεσης από δημόσια δεδομένα — deterministic "
                       "μοντέλο, όχι επενδυτική συμβουλή."),
    }


def stress_impact(exposures: dict[str, float],
                  shocks: dict[str, float]) -> list[dict[str, Any]]:
    """Pure: shock × exposure → impact (testable — οικονομική λογική!)."""
    out: list[dict[str, Any]] = []
    for factor, shock in (shocks or {}).items():
        exp = exposures.get(factor)
        if exp is None or shock is None:
            continue
        if factor == "energy":
            impact = exp * float(shock)  # share × ±% = % κόστους!
            unit = "% κόστους"
        elif factor == "government":
            impact = exp * float(shock)  # share × ±% = % εσόδων!
            unit = "% εσόδων"
        elif factor == "rates":
            # bps × χρέος-προς-έσοδα (προσεγγίζουμε με leverage!)
            impact = exp * float(shock) / 10000.0
            unit = "% πρόσθετων τόκων"
        elif factor == "cyber":
            impact = exp * float(shock)
            unit = "επιχειρησιακό ρίσκο 0-1"
        else:
            impact = exp * float(shock)
            unit = "impact"
        sev = ("high" if abs(impact) >= 0.12
               else "medium" if abs(impact) >= 0.05 else "low")
        out.append({
            "factor": factor, "shock": shock, "exposure": round(exp, 3),
            "impact": round(impact, 4), "unit": unit,
            "severity": sev if impact >= 0 else "positive" if impact > 0 else sev,
            "direction": "αρνητικό" if impact > 0 else "θετικό",
        })
    out.sort(key=lambda x: -abs(x["impact"]))
    return out


async def company_stress(db: Any, key: str,
                         shocks: dict[str, float]) -> dict[str, Any] | None:
    """Stress test: shocks → impacts (deterministic + honest για missing!)."""
    profile = await company_factor_profile(db, key)
    if profile is None:
        return None
    impacts = stress_impact(profile["exposures"], shocks)
    missing = [f for f in shocks
               if f not in profile["exposures"]
               and f in ("energy", "government", "cyber")]
    return {
        "company": profile["company"],
        "shocks": shocks,
        "impacts": impacts,
        "missing_factors": missing,
        "coverage": profile["coverage"],
        "note": ("Deterministic stress: exposure × shock. Όπου δεν υπάρχει "
                 "έκθεση, το λέμε — δεν εφευρίσκουμε."),
        "disclaimer": profile["disclaimer"],
    }
