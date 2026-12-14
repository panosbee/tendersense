"""Candidate score + per-authority calibration (time-aware)."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.core.graph.model import load_active_model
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


def _fit_authority_calibrators(frame, score_col):
    global_cal = LogisticRegression(max_iter=1000)
    global_cal.fit(frame[[score_col]], frame["y"])
    per = {}
    for authority, sub in frame.groupby("dst"):
        if len(sub) < 100 or int(sub["y"].sum()) < 10:
            continue
        cal = LogisticRegression(max_iter=1000)
        cal.fit(sub[[score_col]], sub["y"])
        per[authority] = cal
    return global_cal, per


def _apply(frame, score_col, global_cal, per):
    out = global_cal.predict_proba(frame[[score_col]])[:, 1]
    for authority, cal in per.items():
        mask = frame["dst"] == authority
        if mask.any():
            out[mask] = cal.predict_proba(
                frame.loc[mask, [score_col]])[:, 1]
    return out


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
    for frame in (f25h1, f25h2, f26):
        frame["pair"] = pair.predict_proba(frame[PAIR_FEATURES])[:, 1]
    base_cal = LogisticRegression(max_iter=1000)
    base_cal.fit(
        f25h1[["pair", "authority_prior_rate", "company_prior_rate"]],
        f25h1["y"])
    for frame in (f25h1, f25h2, f26):
        frame["hier"] = base_cal.predict_proba(
            frame[["pair", "authority_prior_rate", "company_prior_rate"]])[:, 1]

    # 2025H2: calibrate on 2025H1; 2026H1: calibrate on 2025H2.
    g1, p1 = _fit_authority_calibrators(f25h1, "hier")
    g2, p2 = _fit_authority_calibrators(f25h2, "hier")
    f25h2["candidate_seg_cal"] = _apply(f25h2, "hier", g1, p1)
    f26["candidate_seg_cal"] = _apply(f26, "hier", g2, p2)

    out = {
        "kind": "candidate_segment_calibration",
        "model_version": active.get("version"),
        "calibration": "2025H1 for 2025H2; 2025H2 for 2026H1",
        "per_authority_calibrators_2025H2": len(p2),
        "note": "Diagnostic only; no artifact/promotion change.",
        "created_at": datetime.now(timezone.utc),
        "2025H2": {},
        "2026H1": {},
    }
    for section, frame in (("2025H2", f25h2), ("2026H1", f26)):
        for col in ("hier", "candidate_seg_cal"):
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
