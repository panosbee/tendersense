"""Per-authority (segment-aware) calibration experiment.

Fit Platt calibrators on 2025H1 raw scores, with an authority-specific
calibrator where sample size allows; fall back to a global calibrator.
Evaluate 2025H2 development and 2026H1 held-out. No artifact change.
"""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np
from sklearn.linear_model import LogisticRegression

from backend.core.graph.model import load_active_model
from backend.db.mongo import get_db
from experiment_hierarchical_v3 import (
    _dates,
    _frame,
    _labels,
    _rates,
    _metrics,
    _segments,
)


async def _raw(bundle, frame) -> np.ndarray:
    names = bundle["feature_names"]
    matrix = frame[names]
    return bundle["base"].predict_proba(matrix)[:, 1]


async def main() -> None:
    db = get_db()
    active = await load_active_model(db)
    if not active:
        raise SystemExit("no active graph model")
    labels = {year: await _labels(db, year) for year in (2024, 2025, 2026)}
    dates = {year: await _dates(db, year) for year in (2024, 2025, 2026)}
    auth24, comp24, g24 = _rates(labels[2024])
    auth25, comp25, g25 = _rates(labels[2024] + labels[2025])
    f25h1 = _frame(labels[2025], dates[2025], "h1", auth24, comp24, g24)
    f25h2 = _frame(labels[2025], dates[2025], "h2", auth24, comp24, g24)
    f26 = _frame(labels[2026], dates[2026], "h1", auth25, comp25, g25)
    for frame in (f25h1, f25h2, f26):
        frame["raw"] = await _raw(active["bundle"], frame)

    global_cal = LogisticRegression(max_iter=1000)
    global_cal.fit(f25h1[["raw"]], f25h1["y"])
    per_auth = {}
    for authority, sub in f25h1.groupby("dst"):
        if len(sub) < 100 or int(sub["y"].sum()) < 10:
            continue
        cal = LogisticRegression(max_iter=1000)
        cal.fit(sub[["raw"]], sub["y"])
        per_auth[authority] = cal

    for frame in (f25h2, f26):
        frame["global_cal"] = global_cal.predict_proba(frame[["raw"]])[:, 1]
        frame["segment_cal"] = frame["global_cal"]
        for authority, cal in per_auth.items():
            mask = frame["dst"] == authority
            if mask.any():
                frame.loc[mask, "segment_cal"] = cal.predict_proba(
                    frame.loc[mask, ["raw"]])[:, 1]
        frame["active"] = active["bundle"]["calibrator"].predict_proba(
            frame[["raw"]])[:, 1]

    out = {
        "kind": "segment_calibration_experiment",
        "model_version": active.get("version"),
        "calibration": "2025H1",
        "test_periods": ["2025H2", "2026H1"],
        "per_authority_calibrators": len(per_auth),
        "note": ("Diagnostic only; no artifact or promotion change."),
        "created_at": datetime.now(timezone.utc),
        "2025H2": {},
        "2026H1": {},
    }
    for section, frame in (("2025H2", f25h2), ("2026H1", f26)):
        for col in ("active", "global_cal", "segment_cal"):
            m = _metrics(frame["y"], frame[col])
            seg = _segments(frame, col)
            out[section][col] = {
                **m,
                "segments_checked": len(seg),
                "segments_brier_failed": sum(
                    1 for x in seg if not x["brier_gate"]),
                "segments_rank_failed": sum(
                    1 for x in seg if not x["rank_gate"]),
            }
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    await db["graph_label_runs"].insert_one(out)


if __name__ == "__main__":
    asyncio.run(main())
