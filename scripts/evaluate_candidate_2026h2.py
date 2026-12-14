"""Evaluate active vs hierarchical candidate on the partial 2026H2 period."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.core.graph.model import load_active_model, predict_many
from backend.db.mongo import get_db
from experiment_hierarchical_v3 import (
    PAIR_FEATURES,
    _dates,
    _frame,
    _labels,
    _metrics,
    _rates,
    _segments,
)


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
    f26h2 = _frame(labels[2026], dates[2026], "h2", auth25, comp25, g25)
    pair = make_pipeline(
        StandardScaler(),
        LogisticRegression(max_iter=2000, C=0.3, random_state=42))
    pair.fit(f24[PAIR_FEATURES], f24["y"])
    f25h1["pair"] = pair.predict_proba(f25h1[PAIR_FEATURES])[:, 1]
    f25h1["active"] = np.asarray(predict_many(
        active["bundle"], f25h1.to_dict("records")))
    calibrator = LogisticRegression(max_iter=1000)
    calibrator.fit(
        f25h1[["pair", "authority_prior_rate", "company_prior_rate"]],
        f25h1["y"])
    f26h2["pair"] = pair.predict_proba(f26h2[PAIR_FEATURES])[:, 1]
    f26h2["active"] = np.asarray(predict_many(
        active["bundle"], f26h2.to_dict("records")))
    f26h2["hierarchical"] = calibrator.predict_proba(
        f26h2[["pair", "authority_prior_rate", "company_prior_rate"]])[:, 1]

    out = {
        "kind": "hierarchical_2026H2_partial",
        "model_version": active.get("version"),
        "period": "2026H2 partial",
        "note": ("Partial period through the latest observed contract; "
                 "not a promotion gate. Diagnostic only."),
        "created_at": datetime.now(timezone.utc),
        "models": {},
    }
    for col in ("active", "pair", "hierarchical"):
        m = _metrics(f26h2["y"], f26h2[col])
        seg = _segments(f26h2, col)
        out["models"][col] = {
            **m,
            "segments_checked": len(seg),
            "segments_rank_failed": sum(
                1 for x in seg if not x["rank_gate"]),
            "segments_brier_failed": sum(
                1 for x in seg if not x["brier_gate"]),
            "segments_rank_pass": sum(
                1 for x in seg if x["rank_gate"]),
            "segments_brier_pass": sum(
                1 for x in seg if x["brier_gate"]),
        }
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    await db["graph_label_runs"].insert_one(out)


if __name__ == "__main__":
    asyncio.run(main())
