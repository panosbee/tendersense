"""Cluster-bootstrap check for the hierarchical candidate vs active model."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.core.graph.model import load_active_model, predict_many
from backend.db.mongo import get_db
from experiment_hierarchical_v3 import (
    PAIR_FEATURES,
    _dates,
    _frame,
    _labels,
    _rates,
)

N_BOOT = 200


def _pr_lift(y, score) -> tuple[float, float]:
    y = np.asarray(y)
    score = np.asarray(score)
    prev = float(y.mean())
    if prev <= 0 or prev >= 1:
        return float("nan"), float("nan")
    k = max(1, int(len(y) * 0.10))
    top = y[np.argsort(-score)[:k]]
    return (float(average_precision_score(y, score)),
            float(top.mean() / prev))


def _bootstrap(frame, groups, rng):
    rows = []
    keys = list(groups)
    for _ in range(N_BOOT):
        pick = rng.integers(0, len(keys), size=len(keys))
        idx = np.concatenate([groups[keys[i]] for i in pick])
        y = frame["y"].to_numpy()[idx]
        if y.min() == y.max():
            continue
        a = _pr_lift(y, frame["active"].to_numpy()[idx])
        c = _pr_lift(y, frame["hierarchical"].to_numpy()[idx])
        rows.append((a[0], c[0], a[1], c[1]))
    arr = np.asarray(rows, dtype=float)
    return {
        "n_samples": int(len(arr)),
        "pr_auc_active_ci95": [round(float(np.nanpercentile(arr[:, 0], 2.5)), 6),
                               round(float(np.nanpercentile(arr[:, 0], 97.5)), 6)],
        "pr_auc_candidate_ci95": [round(float(np.nanpercentile(arr[:, 1], 2.5)), 6),
                                  round(float(np.nanpercentile(arr[:, 1], 97.5)), 6)],
        "pr_auc_diff_ci95": [round(float(np.nanpercentile(arr[:, 1] - arr[:, 0], 2.5)), 6),
                             round(float(np.nanpercentile(arr[:, 1] - arr[:, 0], 97.5)), 6)],
        "pr_auc_candidate_wins_pct": round(float((arr[:, 1] > arr[:, 0]).mean() * 100), 2),
        "lift_diff_ci95": [round(float(np.nanpercentile(arr[:, 3] - arr[:, 2], 2.5)), 6),
                           round(float(np.nanpercentile(arr[:, 3] - arr[:, 2], 97.5)), 6)],
    }


async def main() -> None:
    db = get_db()
    active = await load_active_model(db)
    if not active:
        raise SystemExit("no active graph model")
    labels = {year: await _labels(db, year) for year in (2024, 2025, 2026)}
    dates = {year: await _dates(db, year) for year in (2024, 2025, 2026)}
    auth24, comp24, g24 = _rates(labels[2024])
    auth25, comp25, g25 = _rates(labels[2024] + labels[2025])
    f24 = _frame(labels[2024], dates[2024], "label", auth24, comp24, g24)
    f25h1 = _frame(labels[2025], dates[2025], "h1", auth24, comp24, g24)
    f25h2 = _frame(labels[2025], dates[2025], "h2", auth24, comp24, g24)
    f26 = _frame(labels[2026], dates[2026], "h1", auth25, comp25, g25)

    pair = make_pipeline(
        StandardScaler(),
        LogisticRegression(max_iter=2000, C=0.3, random_state=42))
    pair.fit(f24[PAIR_FEATURES], f24["y"])
    calibrator = LogisticRegression(max_iter=1000)
    for frame in (f25h1, f25h2, f26):
        frame["pair"] = pair.predict_proba(frame[PAIR_FEATURES])[:, 1]
        frame["active"] = np.asarray(predict_many(
            active["bundle"], frame.to_dict("records")))
    calibrator.fit(
        f25h1[["pair", "authority_prior_rate", "company_prior_rate"]],
        f25h1["y"])
    for frame in (f25h2, f26):
        frame["hierarchical"] = calibrator.predict_proba(
            frame[["pair", "authority_prior_rate", "company_prior_rate"]])[:, 1]

    rng = np.random.default_rng(42)
    result = {
        "kind": "hierarchical_bootstrap",
        "model_version": active.get("version"),
        "note": ("Cluster bootstrap over authorities; diagnostic only, "
                 "no artifact/promotion change."),
        "created_at": datetime.now(timezone.utc),
        "2025H2": {},
        "2026H1": {},
    }
    for section, frame in (("2025H2", f25h2), ("2026H1", f26)):
        groups = {key: np.asarray(idx) for key, idx in
                  frame.groupby("dst").indices.items()}
        result[section] = _bootstrap(frame, groups, rng)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    await db["graph_label_runs"].insert_one(result)


if __name__ == "__main__":
    asyncio.run(main())
