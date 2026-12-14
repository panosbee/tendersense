"""🥊 Challenger Model — logistic regression στα ίδια indicators.

Σκοπός (model governance): δεύτερο, ανεξάρτητο μοντέλο για σύγκριση με το
champion (naive Bayes). Εκπαιδεύεται ΜΟΝΟ όταν υπάρχουν αρκετές έγκυρες
εκβάσεις (≥50) — πριν από αυτό δεν υπάρχει (fail-honest, καμία εικασία).

Εκπαίδευση offline (scripts/backtest_risk_model.py) → συντελεστές σε
`model_registry` — καμία online μάθηση, πλήρες audit.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

REGISTRY_COLLECTION = "model_registry"
MIN_TRAIN = 50


def _features(drivers: list[str], codes: list[str]) -> list[int]:
    d = set(drivers or [])
    return [1 if c in d else 0 for c in codes]


def train_challenger(
    resolved: list[dict[str, Any]],
    codes: list[str],
    *,
    min_n: int = MIN_TRAIN,
) -> dict[str, Any] | None:
    """Logistic regression (sklearn) — None όταν τα δεδομένα δεν αρκούν."""
    rows = [p for p in resolved if p.get("outcome") is not None]
    if len(rows) < min_n:
        return None
    y = [int(p.get("outcome") or 0) for p in rows]
    if len(set(y)) < 2:
        return None
    X = [_features(p.get("drivers") or [], codes) for p in rows]
    try:
        from sklearn.linear_model import LogisticRegression
    except Exception:  # noqa: BLE001
        return None
    model = LogisticRegression(C=1.0, max_iter=1000, solver="lbfgs")
    model.fit(X, y)
    probs = [float(p[1]) for p in model.predict_proba(X)]
    brier = sum((p - o) ** 2 for p, o in zip(probs, y, strict=False)) / len(y)
    pos = [p for p, o in zip(probs, y, strict=False) if o == 1]
    neg = [p for p, o in zip(probs, y, strict=False) if o == 0]
    auc = None
    if pos and neg:
        wins = sum(1.0 if a > b else (0.5 if a == b else 0.0)
                   for a in pos for b in neg)
        auc = round(wins / (len(pos) * len(neg)), 4)
    coef = {c: round(float(w), 4)
            for c, w in zip(codes, model.coef_[0], strict=False)}
    intercept = round(float(model.intercept_[0]), 4)
    return {
        "model": "logistic-challenger-v1",
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "n": len(rows), "features": codes,
        "coefficients": coef, "intercept": intercept,
        "in_sample_brier": round(brier, 4), "in_sample_auc": auc,
        "note": ("In-sample μετρικές — ένδειξη μόνο. Η επίσημη σύγκριση "
                 "γίνεται στο επόμενο backtest όταν υπάρχει out-of-sample "
                 "περίοδος."),
    }


def challenger_probability(drivers: list[str], model: dict[str, Any],
                           codes: list[str]) -> float | None:
    """P(δυσχέρεια) από τους συντελεστές (pure, χωρίς sklearn)."""
    try:
        z = float(model.get("intercept") or 0.0)
        coef = model.get("coefficients") or {}
        d = set(drivers or [])
        for c in codes:
            if c in d:
                z += float(coef.get(c) or 0.0)
        return round(1.0 / (1.0 + math.exp(-z)), 4)
    except Exception:  # noqa: BLE001
        return None


async def save_challenger(db: Any, model: dict[str, Any]) -> None:
    await db[REGISTRY_COLLECTION].update_one(
        {"model": model["model"]},
        {"$set": {**model, "active": True}},
        upsert=True)


async def load_challenger(db: Any) -> dict[str, Any] | None:
    return await db[REGISTRY_COLLECTION].find_one(
        {"model": "logistic-challenger-v1", "active": True}, {"_id": 0})
