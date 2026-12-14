"""Sector macro view: NACE mapping + Eurostat context + scenario assumptions."""
from __future__ import annotations

from typing import Any

from backend.core.macro.nace import (
    SECTIONS,
    company_sector,
    sensitivity_profile,
    sector_catalog,
)
from backend.core.macro.eurostat import DATASETS


def _previous_year(period: str) -> str | None:
    parts = str(period or "").split("-")
    if len(parts) != 2 or not parts[0].isdigit():
        return None
    return f"{int(parts[0]) - 1}-{parts[1]}"


def _preferred_series(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    for row in rows:
        dims = row.get("dimensions") or {}
        if dims.get("unit") == "I21" and dims.get("s_adj") in ("SCA", "CA"):
            return row
    for row in rows:
        if (row.get("dimensions") or {}).get("unit") == "I21":
            return row
    return rows[0]


async def macro_snapshot(db: Any, dataset: str | None) -> dict[str, Any]:
    if not dataset:
        return {"available": False, "reason": "no macro dataset for sector"}
    rows = await db["macro_series"].find(
        {"dataset": dataset}, {"_id": 0, "fetched_at": 0},
    ).sort("last_period", -1).to_list(80)
    series = _preferred_series(rows)
    if series is None:
        return {"available": False, "dataset": dataset,
                "reason": "δεν υπάρχουν macro observations"}
    observations = await db["macro_observations"].find(
        {"series_id": series["series_id"]},
        {"_id": 0, "period": 1, "value": 1, "status": 1},
    ).sort("period", 1).to_list(60)
    latest = observations[-1] if observations else None
    if latest is None:
        return {"available": False, "dataset": dataset,
                "reason": "δεν υπάρχουν observations"}
    previous = next(
        (o for o in observations
         if o.get("period") == _previous_year(str(latest.get("period")))),
        None,
    )
    yoy = None
    if previous and float(previous.get("value") or 0) != 0:
        yoy = round(
            100.0 * (float(latest["value"]) - float(previous["value"]))
            / abs(float(previous["value"])), 2)
    return {
        "available": True,
        "dataset": dataset,
        "dataset_label": DATASETS.get(dataset, {}).get("label", dataset),
        "series_id": series.get("series_id"),
        "dimensions": series.get("dimensions") or {},
        "unit": series.get("unit"),
        "period": latest.get("period"),
        "value": latest.get("value"),
        "status": latest.get("status"),
        "previous_period": previous.get("period") if previous else None,
        "previous_value": previous.get("value") if previous else None,
        "yoy_pct": yoy,
        "n": len(observations),
        "source": "eurostat",
        "source_url": series.get("source_url"),
        "updated": series.get("updated"),
    }


def _scenario_impacts(
    coefficients: dict[str, float], base_eur: float | None, basis: str,
) -> list[dict[str, Any]]:
    if base_eur is None or base_eur <= 0:
        return []
    shocks = [
        ("energy_cost", "Ενεργειακό σοκ +20%", 0.20, "cost"),
        ("industrial_cycle", "Βιομηχανική ύφεση -10%", -0.10, "demand"),
        ("construction_cycle", "Κατασκευαστική ύφεση -10%", -0.10, "demand"),
        ("rates", "Επιτόκια +200bps", 0.02, "financing"),
    ]
    out = []
    for key, label, shock, channel in shocks:
        coef = float(coefficients.get(key) or 0.0)
        if coef <= 0:
            continue
        impact = base_eur * coef * shock
        out.append({
            "key": key,
            "label": label,
            "channel": channel,
            "shock": shock,
            "coefficient": coef,
            "impact_eur": round(impact, 2),
            "impact_pct_base": round(100.0 * impact / base_eur, 2),
            "basis": basis,
            "method": "assumption_v1",
        })
    return out


async def company_sector_snapshot(db: Any, company_key: str) -> dict[str, Any]:
    from backend.core.investsense.companies import get_company

    company = await get_company(db, company_key)
    if company is None and len(str(company_key)) == 9:
        market = await db["market_companies"].find_one(
            {"vat": str(company_key)},
            {"vat": 1, "name": 1, "cpv2": 1, "gemi": 1,
             "decayed_eur": 1, "total_eur": 1, "n_contracts": 1})
        if market:
            company = {
                **market,
                "key": str(company_key),
                "contractor_afm": str(company_key),
            }
    if company is None:
        return {"available": False, "reason": "company not found"}
    afm = str(company.get("contractor_afm") or "").strip()
    market = None
    if len(afm) == 9:
        market = await db["market_companies"].find_one(
            {"vat": afm},
            {"name": 1, "cpv2": 1, "gemi": 1, "decayed_eur": 1,
             "total_eur": 1, "n_contracts": 1})
    sector_source = {**company, **market} if market else company
    company = sector_source
    sector = company_sector(sector_source)
    profile = sensitivity_profile(sector["section"])
    macro = await macro_snapshot(db, profile.get("macro_dataset"))
    financials = None
    if len(afm) == 9:
        financials = await db["invest_financials"].find_one(
            {"afm": afm}, sort=[("year", -1)])
    revenue = None
    if financials:
        revenue = (((financials.get("statements") or {}).get("income") or {})
                   .get("revenue"))
    try:
        base_eur = float(revenue) if revenue is not None else None
    except (TypeError, ValueError):
        base_eur = None
    basis = "revenue"
    if base_eur is None:
        base_eur = float(company.get("decayed_eur") or 0) or None
        basis = "public_exposure"
    scenarios = _scenario_impacts(
        profile.get("coefficients") or {}, base_eur, basis)
    return {
        "available": bool(profile.get("available")),
        "company": {
            "key": company_key,
            "name": company.get("name"),
            "vat": afm or None,
        },
        "sector": sector,
        "profile": profile,
        "macro": macro,
        "scenarios": scenarios,
        "note": ("Το macro context είναι παρατηρημένο (Eurostat). Τα "
                 "scenario impacts είναι assumption_v1, όχι πρόβλεψη ή "
                 "calibrated beta."),
    }


async def sector_overview(db: Any) -> dict[str, Any]:
    return {
        "sectors": sector_catalog(),
        "macro_datasets": list(DATASETS),
        "note": ("NACE/KAD/CPV mapping + assumption_v1 sensitivities. "
                 "Calibration requires outcomes."),
    }


FACTOR_LABELS = {
    "energy_cost": "Energy cost",
    "industrial_cycle": "Industrial cycle",
    "construction_cycle": "Construction cycle",
    "rates": "Rates",
}


def sensitivity_matrix() -> dict[str, Any]:
    """NACE × factor heatmap values (assumption_v1, not fitted betas)."""
    columns = [{"key": key, "label": label}
               for key, label in FACTOR_LABELS.items()]
    rows = []
    for section, label in SECTIONS.items():
        profile = sensitivity_profile(section)
        coeffs = profile.get("coefficients") or {}
        rows.append({
            "section": section,
            "label": label,
            "values": [float(coeffs.get(col["key"]) or 0)
                       for col in columns],
        })
    return {
        "columns": columns,
        "rows": rows,
        "method": "assumption_v1",
        "note": ("Δείκτης ευαισθησίας κλάδου (0-1), planning assumption. "
                 "Δεν είναι fitted beta ή πρόβλεψη."),
    }


__all__ = ["company_sector_snapshot", "macro_snapshot", "sector_overview",
           "sensitivity_matrix"]
