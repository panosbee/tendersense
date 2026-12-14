"""FundSense F4b — Eligibility predicates v1 (deterministic, evidence-locked).

v1 αξιολογεί ΜΟΝΟ ό,τι είναι δομημένο: CPV κατηγορίες πρόσκλησης ∩ CPV
προφίλ (δηλωμένα από capabilities + επαληθευμένα από αναθέσεις ΚΗΜΔΗΣ).

Abstention παντού: χωρίς CPV στην πρόσκληση ή χωρίς CPV στο προφίλ →
verdict «unknown» με λόγο — καμία ψευδής βεβαιότητα.
"""
from __future__ import annotations

from typing import Any

from backend.core.fundsense.twin import cpv_division

_FIT_ORDER = {"match": 0, "unknown": 1, "mismatch": 2}
_URGENCY_ORDER = {"expiring": 0, "open": 1, "unknown": 2, "closed": 3}


def _region_overlap(opportunity_region: str, twin_regions: list[str]) -> bool:
    from backend.core.fundsense.bridge import _norm_greek

    opp = _norm_greek(opportunity_region)
    for region in twin_regions:
        twin = _norm_greek(region)
        if twin and (twin in opp or opp in twin):
            return True
    return False


def evaluate(opportunity: dict[str, Any], twin: dict[str, Any]) -> dict[str, Any]:
    """Verdict + λόγοι· προσθέτει σημείωση περιφέρειας όταν υπάρχει δομημένο
    region στην πρόσκληση (δεν αλλάζει verdict από μόνο του — ενημερώνει)."""
    result = _evaluate_core(opportunity, twin)
    opp_region = opportunity.get("region")
    result["opportunity_region"] = opp_region
    declared_regions = [
        r for r in ((twin.get("declared") or {}).get("regions") or []) if r]
    if opp_region:
        if declared_regions and _region_overlap(opp_region, declared_regions):
            result["reasons"].append(
                f"Περιφέρεια: {opp_region} (δηλωμένη δραστηριότητα).")
        elif declared_regions:
            result["reasons"].append(
                f"Η πρόσκληση αφορά {opp_region} — δεν έχεις δηλώσει "
                "δραστηριότητα εκεί.")
        else:
            result["reasons"].append(f"Περιφέρεια πρόσκλησης: {opp_region}.")
    return result


def _evaluate_core(
    opportunity: dict[str, Any], twin: dict[str, Any],
) -> dict[str, Any]:
    opp_divs = sorted({
        d for d in (cpv_division(c) for c in (opportunity.get("cpv_codes") or []))
        if d
    })
    opp_sectors = sorted(
        str(s) for s in (opportunity.get("sectors") or []) if s)
    declared = set((twin.get("declared") or {}).get("cpv_divisions") or [])
    verified = {
        str(v.get("division"))
        for v in (twin.get("verified") or {}).get("cpv_divisions") or []
    }
    twin_divs = declared | verified
    twin_sectors = set(twin.get("sectors") or [])

    cpv_overlap = sorted(set(opp_divs) & twin_divs)
    sector_overlap = sorted(set(opp_sectors) & twin_sectors)

    if opp_divs and twin_divs:
        if cpv_overlap:
            parts = []
            for div in cpv_overlap:
                origins = []
                if div in declared:
                    origins.append("δηλωμένο")
                if div in verified:
                    origins.append("αναθέσεις")
                parts.append(f"{div} ({', '.join(origins)})")
            return {
                "verdict": "match",
                "opportunity_divisions": opp_divs,
                "matched_divisions": cpv_overlap,
                "matched_sectors": sector_overlap,
                "reasons": [
                    "Κοινές κατηγορίες CPV: " + ", ".join(parts),
                    f"Πρόσκληση: {', '.join(opp_divs)} · Προφίλ: {', '.join(sorted(twin_divs))}",
                ],
            }
        if sector_overlap:
            return {
                "verdict": "unknown",
                "opportunity_divisions": opp_divs,
                "matched_divisions": [],
                "matched_sectors": sector_overlap,
                "reasons": [
                    "Οι κατηγορίες CPV διαφέρουν, αλλά οι κλάδοι συμφωνούν: "
                    + ", ".join(sector_overlap) + " — χρειάζεται ανθρώπινη κρίση.",
                ],
            }
        return {
            "verdict": "mismatch",
            "opportunity_divisions": opp_divs,
            "matched_divisions": [],
            "matched_sectors": [],
            "reasons": [
                f"Καμία κοινή κατηγορία — πρόσκληση: {', '.join(opp_divs)} · "
                f"προφίλ: {', '.join(sorted(twin_divs))}",
            ],
        }

    if opp_sectors and twin_sectors:
        if sector_overlap:
            return {
                "verdict": "match",
                "opportunity_divisions": opp_divs,
                "matched_divisions": [],
                "matched_sectors": sector_overlap,
                "reasons": [
                    "Κοινοί κλάδοι (ταξινομία από υπηρεσίες): "
                    + ", ".join(sector_overlap),
                ],
            }
        return {
            "verdict": "mismatch",
            "opportunity_divisions": opp_divs,
            "matched_divisions": [],
            "matched_sectors": [],
            "reasons": [
                "Καμία κοινή κατηγορία/κλάδος — πρόσκληση: "
                f"{', '.join(opp_sectors)} · προφίλ: {', '.join(sorted(twin_sectors))}",
            ],
        }

    missing = []
    if not opp_divs and not opp_sectors:
        missing.append("η πρόσκληση δεν έχει δομημένο σήμα (CPV/κλάδους)")
    if not twin_divs and not twin_sectors:
        missing.append(
            "το προφίλ δεν έχει δηλωμένες υπηρεσίες/CPV ή αναθέσεις")
    return {
        "verdict": "unknown",
        "opportunity_divisions": opp_divs,
        "matched_divisions": [],
        "matched_sectors": [],
        "reasons": [
            "Δεν αξιολογείται αυτόματα: " + "; ".join(missing or
            ["λείπει δομημένο σήμα από τη μία πλευρά"]) + ".",
        ],
    }


def evaluate_fs_row(
    row: dict[str, Any], twin: dict[str, Any],
) -> dict[str, Any]:
    """Eligibility πάνω στο fs_ corpus (EU topics): deterministic ταξινομία
    του τίτλου/προγράμματος ↔ κλάδοι του Twin. Abstention όταν λείπει σήμα."""
    from backend.core.ai.ict_taxonomy import classify_ict_sectors

    text = " ".join(str(x) for x in (
        row.get("title"), row.get("program"), row.get("topic")) if x)
    opp_sectors = classify_ict_sectors(text)
    twin_sectors = {str(s) for s in (twin.get("sectors") or []) if s}

    if not opp_sectors:
        return {
            "verdict": "unknown",
            "opportunity_sectors": [],
            "matched_sectors": [],
            "reasons": ["Ο τίτλος δεν ανιχνεύεται σε γνωστούς κλάδους "
                        "(deterministic ταξινομία) — χρειάζεται ανθρώπινη κρίση."],
        }
    if not twin_sectors:
        return {
            "verdict": "unknown",
            "opportunity_sectors": opp_sectors,
            "matched_sectors": [],
            "reasons": ["Δεν έχεις δηλώσει κλάδους στο προφίλ σου."],
        }
    overlap = sorted(set(opp_sectors) & twin_sectors)
    if overlap:
        return {
            "verdict": "match",
            "opportunity_sectors": opp_sectors,
            "matched_sectors": overlap,
            "reasons": ["Κοινοί κλάδοι: " + ", ".join(overlap),
                        "Πρόσκληση: " + ", ".join(opp_sectors)],
        }
    return {
        "verdict": "mismatch",
        "opportunity_sectors": opp_sectors,
        "matched_sectors": [],
        "reasons": ["Καμία κοινή κατηγορία — πρόσκληση: "
                    + ", ".join(opp_sectors)
                    + " · προφίλ: " + ", ".join(sorted(twin_sectors))],
    }


def annotate_opportunities(
    opportunities: dict[str, Any], twin: dict[str, Any],
) -> dict[str, Any]:
    rows = []
    fit_counts = {"match": 0, "unknown": 0, "mismatch": 0}
    for row in opportunities.get("rows") or []:
        fit = evaluate(row, twin)
        fit_counts[fit["verdict"]] += 1
        rows.append({**row, "fit": fit})
    rows.sort(key=lambda r: r.get("issued_at") or "", reverse=True)
    rows.sort(key=lambda r: (
        _FIT_ORDER[r["fit"]["verdict"]],
        _URGENCY_ORDER.get(r.get("urgency"), 2),
        r.get("days_left") if r.get("days_left") is not None else 10**6,
    ))
    return {
        "rows": rows,
        "total": len(rows),
        "stats": {**opportunities.get("stats", {}), "fit": fit_counts},
        "twin_summary": {
            "vat_number": twin.get("vat_number"),
            "declared_cpv_divisions":
                (twin.get("declared") or {}).get("cpv_divisions") or [],
            "declared_sectors": twin.get("sectors") or [],
            "declared_regions": (twin.get("declared") or {}).get("regions") or [],
            "services_count":
                (twin.get("declared") or {}).get("services_count") or 0,
            "verified_awards_count":
                (twin.get("verified") or {}).get("awards_count") or 0,
            "verified_total_amount_eur":
                (twin.get("verified") or {}).get("total_amount_eur") or 0,
            "has_any_signal": twin.get("has_any_signal", False),
        },
        "generated_at": opportunities.get("generated_at"),
        "methodology": (
            "Eligibility v1: σύγκριση δομημένων σημάτων — κατηγορίες CPV και "
            "κλάδοι (ταξινομία από δηλωμένες υπηρεσίες, deterministic λεξικό). "
            "Τα CPV του προφίλ προέρχονται από δηλωμένες υπηρεσίες και από "
            "πραγματικές αναθέσεις ΚΗΜΔΗΣ (join ΑΦΜ). Αν λείπει δομημένο σήμα "
            "από μία πλευρά ή τα σήματα συγκρούονται → «Ασαφές» (abstention), "
            "ποτέ ψευδής βεβαιότητα."
        ),
    }
