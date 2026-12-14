"""🧪 Model Governance — τεκμηρίωση, backtesting, calibration, challenger.

Institutional-grade διαφάνεια για το Bayesian Risk model:
- MODEL_SPEC: η πλήρης προδιαγραφή (prior, indicators, LRs, horizon) σε
  machine-readable μορφή — η πηγή του model card.
- calibration_table / brier_summary / auc_score: pure, testable μετρικές.
- evaluate_predictions: το πλήρες report (χρησιμοποιείται από το
  scripts/backtest_risk_model.py και το /model-governance endpoint).

Αρχή: ΠΟΤΕ εικασία — αν τα resolved δείγματα είναι λίγα, το λέμε ρητά
(`n_resolved`, `ready: false`, `needed_for_calibration`).
Fail-honest παντού.
"""
from __future__ import annotations

from statistics import mean
from typing import Any

MODEL_VERSION = "bayes-risk-v1.0"
MIN_RESOLVED_FOR_CALIBRATION = 50
MIN_RESOLVED_FOR_CHALLENGER = 50
CALIBRATION_BINS = 5


def calibration_table(resolved: list[dict[str, Any]],
                      bins: int = CALIBRATION_BINS) -> list[dict[str, Any]]:
    """Predicted vs observed ανά bin — «όταν λέμε 20%, πόσο συχνά συμβαίνει;»."""
    rows: list[list[float]] = [[] for _ in range(bins)]
    hurts: list[list[int]] = [[] for _ in range(bins)]
    for p in resolved:
        prob = float(p.get("probability") or 0.0)
        outcome = int(p.get("outcome") or 0)
        idx = min(bins - 1, max(0, int(prob * bins)))
        rows[idx].append(prob)
        hurts[idx].append(outcome)
    table: list[dict[str, Any]] = []
    for i in range(bins):
        n = len(rows[i])
        if not n:
            continue
        table.append({
            "bin": f"{int(i * 100 / bins)}-{int((i + 1) * 100 / bins)}%",
            "n": n,
            "predicted_mean": round(mean(rows[i]), 4),
            "observed_rate": round(sum(hurts[i]) / n, 4),
            "calibration_error": round(
                abs(mean(rows[i]) - sum(hurts[i]) / n), 4),
        })
    return table


def brier_summary(resolved: list[dict[str, Any]],
                  base_rate: float = 0.08) -> dict[str, Any]:
    """Brier + baseline + skill score (θετικό = καλύτερο από τυφλό prior)."""
    if not resolved:
        return {"n": 0, "mean_brier": None, "baseline_brier": None,
                "skill_score": None}
    brier = mean(float(p.get("brier") or 0.0) for p in resolved)
    baseline = mean((base_rate - int(p.get("outcome") or 0)) ** 2
                    for p in resolved)
    skill = (1.0 - brier / baseline) if baseline > 0 else None
    return {
        "n": len(resolved),
        "mean_brier": round(brier, 4),
        "baseline_brier": round(baseline, 4),
        "skill_score": round(skill, 4) if skill is not None else None,
        "note": ("Brier <0.25 = καλύτερο από αβοήθητο· skill >0 = "
                 "καλύτερο από σταθερό prior."),
    }


def auc_score(resolved: list[dict[str, Any]]) -> float | None:
    """ROC AUC (pairwise, χωρίς sklearn) — διάκριση hits vs non-hits."""
    pos = [float(p.get("probability") or 0.0) for p in resolved
           if int(p.get("outcome") or 0) == 1]
    neg = [float(p.get("probability") or 0.0) for p in resolved
           if int(p.get("outcome") or 0) == 0]
    if not pos or not neg:
        return None
    wins = 0.0
    for a in pos:
        for b in neg:
            if a > b:
                wins += 1.0
            elif a == b:
                wins += 0.5
    return round(wins / (len(pos) * len(neg)), 4)


def model_usage(active: list[dict[str, Any]]) -> dict[str, Any]:
    """Χρήση μοντέλου: κατανομή probability + συχνότητα drivers."""
    if not active:
        return {"n": 0, "prob_bands": {}, "top_drivers": []}
    bands: dict[str, int] = {"<10%": 0, "10-20%": 0, "20-50%": 0, "50%+": 0}
    drivers: dict[str, int] = {}
    for p in active:
        prob = float(p.get("probability") or 0.0)
        if prob < 0.10:
            bands["<10%"] += 1
        elif prob < 0.20:
            bands["10-20%"] += 1
        elif prob < 0.50:
            bands["20-50%"] += 1
        else:
            bands["50%+"] += 1
        for code in p.get("drivers") or []:
            drivers[code] = drivers.get(code, 0) + 1
    top = sorted(drivers.items(), key=lambda kv: -kv[1])[:9]
    return {"n": len(active), "prob_bands": bands,
            "top_drivers": [{"code": c, "n": n} for c, n in top]}


def evaluate_predictions(
    predictions: list[dict[str, Any]],
    *,
    model_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Το πλήρες governance report (deterministic, χωρίς I/O)."""
    resolved = [p for p in predictions if p.get("outcome") is not None]
    active = [p for p in predictions if p.get("outcome") is None]
    n_res = len(resolved)
    ready = n_res >= MIN_RESOLVED_FOR_CALIBRATION
    return {
        "model_version": MODEL_VERSION,
        "generated_at": None,  # ο caller βάζει timestamp
        "n_predictions": len(predictions),
        "n_resolved": n_res,
        "n_active": len(active),
        "calibration_ready": ready,
        "needed_for_calibration": max(
            0, MIN_RESOLVED_FOR_CALIBRATION - n_res),
        "brier": brier_summary(resolved),
        "auc": auc_score(resolved),
        "calibration": calibration_table(resolved) if ready else [],
        "usage": model_usage(active),
        "challenger_ready": n_res >= MIN_RESOLVED_FOR_CHALLENGER,
        "needed_for_challenger": max(
            0, MIN_RESOLVED_FOR_CHALLENGER - n_res),
        "spec": model_spec or {},
        "note": ("Fail-honest: calibration/challenger ενεργοποιούνται μόνο "
                 "με ≥{} έγκυρες εκβάσεις. Μέχρι τότε: usage + spec + "
                 "Brier readiness.".format(MIN_RESOLVED_FOR_CALIBRATION)),
    }

def model_spec() -> dict[str, Any]:
    """Machine-readable προδιαγραφή του champion (πηγή του model card)."""
    from backend.core.investsense.risk_bayes import (
        BASE_RATE,
        HORIZON_DAYS,
        INDICATORS,
    )

    return {
        "version": MODEL_VERSION,
        "method": "Naive Bayes log-odds (likelihood ratios)",
        "base_rate": BASE_RATE,
        "horizon_days": HORIZON_DAYS,
        "indicators": [
            {"code": c, "label": i["label"], "lr": i["lr"]}
            for c, i in INDICATORS.items()
        ],
        "outcome_definition": ("material deterioration ή sanctions hit "
                               "εντός ορίζοντα"),
        "intended_use": ("Early warning σε advisory/institutional "
                         "workflows — ΟΧΙ πιστωτική απόφαση/rating."),
        "assumptions": [
            "Conditional independence των indicators (naive Bayes).",
            "LRs = συντηρητικές αρχικές εκτιμήσεις, recalibrated με εκβάσεις.",
            "Outcome proxy = risk_direction material deterioration/sanctions.",
        ],
        "limitations": [
            "Μικρό δείγμα εκβάσεων έως σήμερα (horizon 12 μήνες).",
            "Κάλυψη εξαρτάται από διαθεσιμότητα financials (ΓΕΜΗ).",
            "Δεν ενσωματώνει μακρο-παράγοντες ή market-implied signals.",
        ],
        "governance": {
            "versioning": "Κάθε αλλαγή prior/LR/indicators = νέα version.",
            "calibration_min_n": MIN_RESOLVED_FOR_CALIBRATION,
            "challenger_min_n": MIN_RESOLVED_FOR_CHALLENGER,
            "review": "Μηνιαίο backtest (scripts/backtest_risk_model.py).",
        },
    }
