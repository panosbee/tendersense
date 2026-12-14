"""🎯 Exit Readiness — «πόσο έτοιμη είναι η Χ για exit;» (0-100)

Deterministic score από 6 παράγοντες με ΔΗΛΩΜΕΝΑ βάρη (configurable):
μέγεθος, ανάπτυξη, εξάρτηση από δημόσιο, συγκέντρωση πελατών, διαφάνεια,
ελκυστικότητα κλάδου. Κάθε παράγοντας με score + evidence + «τι λείπει».

Ο χρήστης (advisor) μπορεί να αλλάξει τα βάρη — το default είναι αφετηρία,
όχι αλήθεια. Ρητά: ΔΕΝ είναι επενδυτική συμβουλή.
"""
from __future__ import annotations

import math
from statistics import median
from typing import Any

DEFAULT_WEIGHTS: dict[str, float] = {
    "scale": 0.25,
    "growth": 0.20,
    "public_dependence": 0.20,
    "concentration": 0.15,
    "transparency": 0.10,
    "market": 0.10,
}

FACTOR_LABELS: dict[str, str] = {
    "scale": "Μέγεθος (έσοδα)",
    "growth": "Ανάπτυξη",
    "public_dependence": "Εξάρτηση από δημόσιο",
    "concentration": "Συγκέντρωση πελατών",
    "transparency": "Διαφάνεια/διακυβέρνηση",
    "market": "Ελκυστικότητα κλάδου",
}

DISCLAIMER = ("Exit Readiness = ενδεικτικό deterministic score από δημόσια "
              "δεδομένα. ΔΕΝ είναι επενδυτική συμβουλή, αποτίμηση ή εγγύηση "
              "πώλησης.")


def _band(score: float) -> tuple[str, str]:
    if score >= 75:
        return "A", "Ώριμο για exit συζήτηση"
    if score >= 60:
        return "B", "Κοντά — λείπουν λίγα"
    if score >= 45:
        return "C", "Χρειάζεται δουλειά σε 2-3 άξονες"
    return "D", "Πρόωρο — προτεραιότητα στην ανάπτυξη"


def score_scale(revenue: float | None) -> float | None:
    if revenue is None:
        return None
    bands = [(1e6, 20), (5e6, 40), (2e7, 60), (5e7, 80)]
    for cap, val in bands:
        if revenue < cap:
            return float(val)
    return 100.0


def score_growth(growth_pct: float | None) -> float | None:
    if growth_pct is None:
        return None
    g = float(growth_pct)
    # -30% → 0, 0% → 50, +30% → 100 (γραμμικά, clamp)
    return round(max(0.0, min(100.0, 50.0 + g * (50.0 / 30.0))), 1)


def score_public_dependence(public_share_pct: float | None) -> float | None:
    """Χαμηλή εξάρτηση = πιο ελκυστικό για PE (diversified revenue)."""
    if public_share_pct is None:
        return None
    s = float(public_share_pct)
    if s <= 30:
        return 100.0
    if s <= 60:
        return 70.0
    if s <= 85:
        return 45.0
    return 20.0


def score_concentration(n_orgs: int | None) -> float | None:
    if n_orgs is None:
        return None
    n = int(n_orgs)
    if n >= 20:
        return 100.0
    if n >= 10:
        return 80.0
    if n >= 5:
        return 55.0
    return 30.0


def score_transparency(*, has_financials: bool, revenue: bool,
                       sanctions_hit: bool, listed: bool = False) -> float:
    s = 20.0
    if has_financials:
        s += 40.0
    if revenue:
        s += 10.0
    if not sanctions_hit:
        s += 20.0
    if listed:
        s += 10.0
    return min(100.0, s)


def score_market(growth_pct: float | None) -> float | None:
    """Ελκυστικότητα κλάδου: median growth των ομοειδών."""
    if growth_pct is None:
        return None
    g = float(growth_pct)
    return round(max(0.0, min(100.0, 50.0 + g * (50.0 / 20.0))), 1)


def compute_exit_score(factors: list[dict[str, Any]],
                       weights: dict[str, float] | None = None
                       ) -> dict[str, Any]:
    """Weighted average με renormalization όπου λείπει παράγοντας."""
    w = dict(DEFAULT_WEIGHTS)
    if weights:
        for k, v in weights.items():
            if k in w and isinstance(v, (int, float)) and v >= 0:
                w[k] = float(v)
    total_w = sum(w.values()) or 1.0
    # normalize weights to 1
    w = {k: v / total_w for k, v in w.items()}
    num = 0.0
    used = 0.0
    missing: list[str] = []
    for f in factors:
        code = f.get("code")
        score = f.get("score")
        if score is None:
            missing.append(code or "")
            continue
        num += float(score) * w.get(code, 0.0)
        used += w.get(code, 0.0)
    score = round(num / used, 1) if used > 0 else None
    band, band_label = _band(float(score or 0))
    improves = []
    for f in factors:
        if f.get("score") is not None and float(f["score"]) < 60:
            improves.append({
                "code": f.get("code"),
                "label": f.get("label"),
                "score": f.get("score"),
                "action": f.get("action"),
            })
    improves.sort(key=lambda x: float(x["score"]))
    return {
        "score": score,
        "band": band if score is not None else None,
        "band_label": band_label if score is not None else None,
        "weights": {k: round(v, 3) for k, v in w.items()},
        "missing_factors": missing,
        "coverage": round(1.0 - len(missing) / len(factors), 2)
        if factors else 0.0,
        "improvements": improves,
    }


async def exit_readiness(db: Any, vat: str,
                         weights: dict[str, float] | None = None
                         ) -> dict[str, Any]:
    """Συλλογή δεδομένων + score + «τι λείπει» (fail-honest)."""
    from backend.core.investsense.comparables import find_comparables
    from backend.core.investsense.risk_direction import \
        company_risk_direction

    mc = await db["market_companies"].find_one(
        {"vat": str(vat)}, {"_id": 0})
    if not mc:
        return {"available": False, "reason": "Η εταιρεία δεν είναι στον γράφο",
                "vat": vat}
    fin = await db["invest_financials"].find_one(
        {"afm": str(vat)}, sort=[("year", -1)])
    inc = ((fin or {}).get("statements") or {}).get("income") or {}
    rev = inc.get("revenue")
    rd = None
    try:
        rd = await company_risk_direction(db, str(vat))
    except Exception:  # noqa: BLE001
        rd = None
    flags = {f.get("code") for f in ((rd or {}).get("flags") or [])}
    inputs = (rd or {}).get("inputs") or {}

    public_eur = float(mc.get("decayed_eur") or 0)
    public_share = (round(100.0 * public_eur / float(rev), 1)
                    if rev and float(rev) > 0 else None)
    listed = bool(mc.get("listed"))

    # Ελκυστικότητα κλάδου: median growth ομοειδών (δείγμα)
    market_growth = None
    cpv2 = mc.get("cpv2")
    if cpv2:
        vals = []
        async for c in db["market_companies"].find(
                {"cpv2": cpv2, "growth_pct": {"$ne": None}},
                {"_id": 0, "growth_pct": 1}).limit(200):
            try:
                vals.append(float(c["growth_pct"]))
            except (TypeError, ValueError):
                continue
        if vals:
            market_growth = round(median(vals), 2)

    factors = [
        {"code": "scale", "label": FACTOR_LABELS["scale"],
         "score": score_scale(float(rev) if rev else None),
         "value": rev,
         "evidence": "revenue (ΓΕΜΗ)" if rev else "λείπουν έσοδα",
         "action": "Δημοσίευσε οικονομικές καταστάσεις (ΓΕΜΗ) για μέτρηση"},
        {"code": "growth", "label": FACTOR_LABELS["growth"],
         "score": score_growth(mc.get("growth_pct")),
         "value": mc.get("growth_pct"),
         "evidence": "growth % δημόσιων συμβάσεων (γράφος)",
         "action": "Ανάπτυξη εσόδων / νέες αγορές"},
        {"code": "public_dependence",
         "label": FACTOR_LABELS["public_dependence"],
         "score": score_public_dependence(public_share),
         "value": public_share,
         "evidence": "δημόσια έσοδα / revenue",
         "action": "Μείωσε την εξάρτηση από το Δημόσιο (ιδιωτικά έσοδα)"},
        {"code": "concentration", "label": FACTOR_LABELS["concentration"],
         "score": score_concentration(mc.get("n_orgs")),
         "value": mc.get("n_orgs"),
         "evidence": "πλήθος δημόσιων φορέων (γράφος)",
         "action": "Αύξησε τη διασπορά πελατών"},
        {"code": "transparency", "label": FACTOR_LABELS["transparency"],
         "score": score_transparency(
             has_financials=bool(inputs.get("has_financials") or fin),
             revenue=bool(rev),
             sanctions_hit=bool("sanctions_hit" in flags),
             listed=listed),
         "value": {"has_financials": bool(fin), "sanctions_hit":
                   "sanctions_hit" in flags, "listed": listed},
         "evidence": "financials + κυρώσεις + εισηγμένη",
         "action": "Πλήρης οικονομική διαφάνεια + καθαρό μητρώο"},
        {"code": "market", "label": FACTOR_LABELS["market"],
         "score": score_market(market_growth),
         "value": market_growth,
         "evidence": "median growth κλάδου (ομοειδείς)",
         "action": "Τοποθέτηση σε αναπτυσσόμενο κλάδο"},
    ]
    result = compute_exit_score(factors, weights)
    result.update({
        "available": True,
        "vat": str(vat),
        "company": mc.get("name"),
        "factors": factors,
        "disclaimer": DISCLAIMER,
        "note": ("Το score είναι αφετηρία — τα βάρη είναι configurable και "
                 "το τελικό πλαίσιο το ορίζει ο advisor/πελάτης."),
    })
    return result
