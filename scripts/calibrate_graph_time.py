"""Time-aware calibration experiment: train 2024, calibrate 2025H1, test 2025H2."""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.core.graph.labels import FEATURES, TARGET, TRAIN_YEAR
from backend.core.graph.model import save_model
from backend.db.mongo import get_db


def _dt(value):
    if isinstance(value, datetime):
        return value
    if value:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _metrics(y, score):
    y = np.asarray(y)
    score = np.asarray(score)
    prevalence = float(y.mean()) if len(y) else 0.0
    order = np.argsort(-score)
    k = max(1, int(len(y) * 0.10))
    top = y[order[:k]]
    return {
        "n": int(len(y)),
        "prevalence": round(prevalence, 6),
        "pr_auc": round(float(average_precision_score(y, score)), 6),
        "roc_auc": round(float(roc_auc_score(y, score)), 6),
        "brier": round(float(brier_score_loss(y, np.clip(score, 0, 1))), 6),
        "precision_at_10pct": round(float(top.mean()), 6),
        "lift_at_10pct": round(float(top.mean() / prevalence), 3) if prevalence else None,
    }


async def main() -> None:
    db = get_db()
    labels = [d async for d in db["graph_labels"].find(
        {"target": TARGET, "as_of_year": {"$in": [2024, 2025]}},
        {"label": 1, "as_of_year": 1, "src": 1, "dst": 1, "features": 1})]
    pair_dates: dict[tuple[str, str], list[datetime]] = defaultdict(list)
    async for e in db["graph_edges"].find(
            {"relation": "AWARDED_CONTRACT_TO",
             "valid_from": {"$gte": datetime(2025, 1, 1, tzinfo=timezone.utc),
                            "$lt": datetime(2026, 1, 1, tzinfo=timezone.utc)}},
            {"src": 1, "dst": 1, "valid_from": 1}):
        when = _dt(e.get("valid_from"))
        if when:
            pair_dates[(e.get("src"), e.get("dst"))].append(when)
    rows = []
    for d in labels:
        pair = (d.get("src"), d.get("dst"))
        dates = pair_dates.get(pair, [])
        when = min(dates) if dates else None
        h1 = 1 if when and when.month <= 6 else 0
        h2 = 1 if when and when.month >= 7 else 0
        rows.append({
            "year": int(d["as_of_year"]),
            "label": int(d["label"]),
            "h1": h1,
            "h2": h2,
            **{f: float((d.get("features") or {}).get(f, 0.0)) for f in FEATURES},
        })
    df = pd.DataFrame(rows)
    train = df[df["year"] == TRAIN_YEAR]
    test = df[df["year"] == 2025]
    model = make_pipeline(
        StandardScaler(),
        LogisticRegression(max_iter=2000, C=0.5, random_state=42))
    model.fit(train[FEATURES], train["label"])
    score_cal = model.predict_proba(test[FEATURES])[:, 1]
    y_h1 = test["h1"].to_numpy()
    y_h2 = test["h2"].to_numpy()
    calibrator = LogisticRegression(max_iter=1000)
    calibrator.fit(score_cal.reshape(-1, 1), y_h1)
    score_h2_cal = calibrator.predict_proba(score_cal.reshape(-1, 1))[:, 1]
    result = {
        "target": TARGET,
        "train_year": 2024,
        "calibration_period": "2025H1",
        "test_year": 2025,
        "test_period": "2025H2",
        "decision_mode": "time_aware_calibrated",
        "h1_rows": int(len(y_h1)),
        "h2_rows": int(len(y_h2)),
        "h1_positive_rate": round(float(y_h1.mean()), 6),
        "h2_positive_rate": round(float(y_h2.mean()), 6),
        "h2_raw": _metrics(y_h2, score_cal),
        "h2_calibrated": _metrics(y_h2, score_h2_cal),
        "h2_prevalence_baseline": _metrics(
            y_h2, np.full(len(y_h2), float(y_h2.mean()))),
    }
    result["probability_gate"] = {
        "passed": bool(
            result["h2_calibrated"]["brier"] < result["h2_raw"]["brier"]
            and result["h2_calibrated"]["brier"]
            < result["h2_prevalence_baseline"]["brier"]),
        "raw_brier": result["h2_raw"]["brier"],
        "calibrated_brier": result["h2_calibrated"]["brier"],
        "constant_brier": result["h2_prevalence_baseline"]["brier"],
    }
    result["calibration_gate"] = result["probability_gate"]
    if result["probability_gate"]["passed"]:
        meta = await save_model(
            db, base=model, calibrator=calibrator,
            feature_names=list(FEATURES), metrics=result,
            metadata={"train_year": 2024,
                      "calibration_period": "2025H1",
                      "test_period": "2025H2",
                      "decision_mode": "time_aware_calibrated",
                      "production_ready": False,
                      "requires_next_period": True})
        result["model_version"] = meta["version"]
    else:
        result["model_version"] = None
    print(json.dumps(result, ensure_ascii=False, indent=2))
    await db["graph_label_runs"].insert_one({
        **result, "created_at": datetime.now(timezone.utc),
        "dataset_version": "contract-labels-v1",
    })


if __name__ == "__main__":
    asyncio.run(main())
