"""Bayesian Risk Projection — «πόσο πιθανό» (adapted από XDART-Φ, μηχανή
bayesian_fuzzy του Αίολου: likelihood ratios + Brier accountability).

ΣΕ ΑΝΤΙΘΕΣΗ με το risk_direction (κατεύθυνση ok/deteriorating), εδώ βγαίνει
**calibrated πιθανότητα**: P(δυσχέρεια εντός 12μήνου) = σ(log-odds₀ + Σ log LRᵢ)
από **deterministic indicators των ΔΙΚΩΝ ΜΑΣ δεδομένων** (financials/awards/
sanctions) — ΚΑΘΕ driver με τη συμβολή του (ΠΟΤΕ μαύρο κουτί!).

Τα priors/LRs είναι **αρχικές εκτιμήσεις** — recalibrated καθώς συσσωρεύονται
εκβάσεις (κάθε prediction αποθηκεύεται και βαθμολογείται με **Brier score**:
«το AI μας είχε δίκιο;» — predictive accountability!).
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

PREDICTIONS_COLLECTION = "invest_risk_predictions"

# P(δυσχέρεια/12μ) base rate — αρχικό prior (θα recalibrate από Brier data!)
BASE_RATE = 0.08
HORIZON_DAYS = 365

# Likelihood Ratios: P(indicator | δυσχέρεια) / P(indicator | όχι).
# Συντηρητικές αρχικές τιμές — documented, όχι κρυφές!
INDICATORS: dict[str, dict[str, Any]] = {
    "sanctions_hit": {"lr": 8.0, "label": "Ταίριασμα κυρώσεων (FISMA)"},
    "negative_equity": {"lr": 6.0, "label": "Αρνητικά ίδια κεφάλαια"},
    "deep_loss": {"lr": 3.5, "label": "Ζημιά >50% κύκλου εργασιών"},
    "high_leverage": {"lr": 2.5, "label": "Net Debt/EBITDA > 4x"},
    "debt_without_ebitda": {"lr": 2.5, "label": "Χρέος χωρίς κάλυψη EBITDA"},
    "liquidity_gap": {"lr": 2.2, "label": "Current ratio < 1"},
    "negative_margins": {"lr": 2.0, "label": "Καθαρό περιθώριο < -10%"},
    "awards_decline": {"lr": 1.8, "label": "Δημόσιες συμβάσεις -50% YoY"},
    "no_recent_activity": {"lr": 1.5, "label": "Καμία νέα ανάθεση 18+ μήνες"},
}

DISCLAIMER = ("Bayesian projection από δημόσια δεδομένα — αρχικά priors, "
              "βαθμονομούνται με Brier scores καθώς ωριμάζουν οι εκβάσεις. "
              "ΔΕΝ αποτελεί πιστωτική απόφαση.")


def compute_probability(active: dict[str, bool],
                        missing: set[str] | None = None) -> dict[str, Any]:
    """Naive Bayes log-odds: prior + Σ log(LR) ανά ενεργό indicator.

    Επιστρέφει probability + drivers (ταξινομημένα κατά συμβολή!) + coverage.
    """
    missing = set(missing or set())
    log_odds0 = math.log(BASE_RATE / (1.0 - BASE_RATE))
    log_odds = log_odds0
    drivers: list[dict[str, Any]] = []
    for code, info in INDICATORS.items():
        if active.get(code):
            contribution = math.log(float(info["lr"]))
            log_odds += contribution
            drivers.append({"code": code, "label": info["label"],
                            "lr": info["lr"],
                            "log_odds": round(contribution, 3)})
    drivers.sort(key=lambda d: -d["log_odds"])
    probability = 1.0 / (1.0 + math.exp(-log_odds))
    total = len(INDICATORS)
    coverage = round(1.0 - (len(missing) / total), 2) if total else 0.0
    return {
        "probability": round(probability, 4),
        "prior": BASE_RATE,
        "horizon_days": HORIZON_DAYS,
        "drivers": drivers,
        "coverage": coverage,
        "missing": sorted(missing),
        "disclaimer": DISCLAIMER,
    }


def brier_score(probability: float, outcome: int) -> float:
    """Brier = (p - o)² — 0 τέλειο, 0.25 αβοήθητο."""
    return round((float(probability) - float(outcome)) ** 2, 4)


async def company_risk_probability(db: Any, key: str) -> dict[str, Any] | None:
    """Indicators από τον risk_direction (reuse — μηδέν νέο fetching!) →
    probability + store prediction (dedup 1/ημέρα/εταιρεία)."""
    from backend.core.investsense.risk_direction import \
        company_risk_direction

    rd = await company_risk_direction(db, key)
    if rd is None:
        return None
    flags = {f.get("code"): f for f in (rd.get("flags") or [])}
    inputs = rd.get("inputs") or {}
    active = {code: (code in flags) for code in INDICATORS}
    missing: set[str] = set()
    if not inputs.get("has_financials"):
        missing.update({"negative_equity", "deep_loss", "high_leverage",
                        "debt_without_ebitda", "liquidity_gap",
                        "negative_margins"})
    if not inputs.get("awards_total"):
        missing.update({"awards_decline", "no_recent_activity"})

    result = compute_probability(active, missing)
    result["company"] = rd.get("company")
    result["direction_level"] = rd.get("level")
    result["direction_label"] = rd.get("level_label")

    # Prediction store (Brier accountability — dedup ανά ημέρα+εταιρεία!)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pred_key = f"{key}:{day}"
    company = rd.get("company") or {}
    await db[PREDICTIONS_COLLECTION].update_one(
        {"key": pred_key},
        {"$setOnInsert": {
            "key": pred_key,
            "company_key": key,
            "afm": company.get("afm"),
            "name": company.get("name"),
            "probability": result["probability"],
            "drivers": [d["code"] for d in result["drivers"]],
            "made_at": datetime.now(timezone.utc),
            "resolve_by": datetime.now(timezone.utc)
            + timedelta(days=HORIZON_DAYS),
            "outcome": None, "brier": None, "resolved_at": None,
        }},
        upsert=True)
    return result


def prediction_outcome(direction_level: str | None,
                       current_flags: set[str]) -> int:
    """Deterministic resolution: «δυσχέρεια» = material deterioration
    ή sanctions hit."""
    if direction_level == "material_deterioration":
        return 1
    if "sanctions_hit" in current_flags:
        return 1
    return 0


async def resolve_due_predictions(db: Any, *, limit: int = 100) -> dict:
    """Ληγμένες προβλέψεις → outcome + Brier (§wisdom του Αίολου)."""
    from backend.core.investsense.risk_direction import \
        company_risk_direction

    now = datetime.now(timezone.utc)
    stats = {"checked": 0, "resolved": 0}
    async for p in db[PREDICTIONS_COLLECTION].find(
            {"outcome": None, "resolve_by": {"$lte": now}}).limit(limit):
        stats["checked"] += 1
        try:
            rd = await company_risk_direction(db, str(p.get("company_key")))
        except Exception:  # noqa: BLE001
            rd = None
        flags = {f.get("code") for f in ((rd or {}).get("flags") or [])}
        outcome = prediction_outcome((rd or {}).get("level"), flags)
        await db[PREDICTIONS_COLLECTION].update_one(
            {"_id": p["_id"]},
            {"$set": {"outcome": outcome,
                      "brier": brier_score(p.get("probability") or 0.0,
                                           outcome),
                      "resolved_at": now}})
        stats["resolved"] += 1
    return stats


async def predictions_stats(db: Any) -> dict[str, Any]:
    """Λίστα + Brier stats: μέσο Brier, calibration ανά bin."""
    preds = []
    async for p in db[PREDICTIONS_COLLECTION].find({}).sort(
            "made_at", -1).limit(200):
        p.pop("_id", None)
        for k in ("made_at", "resolve_by", "resolved_at"):
            if isinstance(p.get(k), datetime):
                p[k] = p[k].isoformat()
        preds.append(p)
    resolved = [p for p in preds if p.get("outcome") is not None]
    brier = (round(sum(float(p["brier"]) for p in resolved)
                   / len(resolved), 4) if resolved else None)
    bins: dict[str, dict[str, int]] = {}
    for p in resolved:
        b = int(float(p.get("probability") or 0) * 5)  # 0-0.2..0.8-1.0
        key_b = f"{b * 20}-{(b + 1) * 20}%"
        bins.setdefault(key_b, {"n": 0, "hits": 0})
        bins[key_b]["n"] += 1
        bins[key_b]["hits"] += int(p["outcome"])
    return {
        "predictions": preds[:50],
        "total": len(preds),
        "resolved": len(resolved),
        "mean_brier": brier,
        "calibration": bins,
        "note": ("Brier <0.25 = καλύτερο από αβοήθητο· calibration bins: "
                 "ανά 20% probability → % πραγματικών δυσχεριών."),
        "disclaimer": DISCLAIMER,
    }
