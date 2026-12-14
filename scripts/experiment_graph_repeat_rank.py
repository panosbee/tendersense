"""Diagnostic: does repeat-pair history recover within-authority ranking?

The global model can pass aggregate calibration while failing high-prevalence
authorities. This script compares the active score with pair-history signals
without changing the active artifact. 2025H2 is the developmental check;
2026H1 is only a held-out readout.
"""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

from backend.core.graph.labels import FEATURES, TARGET
from backend.core.graph.model import load_active_model, predict_many
from backend.db.mongo import get_db

MIN_N = 200
MIN_POS = 20


def _dt(value):
    if isinstance(value, datetime):
        return value
    if value:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _metrics(y, score) -> dict:
    y = np.asarray(y)
    score = np.asarray(score)
    prevalence = float(y.mean()) if len(y) else 0.0
    order = np.argsort(-score)
    k = max(1, int(len(y) * 0.10))
    top = y[order[:k]]
    constant = np.full(len(y), prevalence) if len(y) else np.array([])
    return {
        "n": int(len(y)),
        "positives": int(y.sum()),
        "prevalence": round(prevalence, 6),
        "pr_auc": round(float(average_precision_score(y, score)), 6),
        "roc_auc": round(float(roc_auc_score(y, score)), 6),
        "brier": round(float(brier_score_loss(y, np.clip(score, 0, 1))), 6),
        "constant_brier": round(float(brier_score_loss(y, constant)), 6),
        "precision_at_10pct": round(float(top.mean()), 6),
        "lift_at_10pct": round(float(top.mean() / prevalence), 3) if prevalence else None,
    }


def _gate(metrics: dict) -> bool:
    return bool(
        metrics["n"] >= MIN_N
        and metrics["positives"] >= MIN_POS
        and metrics["brier"] < metrics["constant_brier"]
        and metrics["pr_auc"] > metrics["prevalence"]
        and (metrics["lift_at_10pct"] or 0) >= 1.2
    )


async def _pair_dates(db, start: datetime, end: datetime) -> dict:
    out = {}
    async for edge in db["graph_edges"].find(
            {"relation": "AWARDED_CONTRACT_TO",
             "valid_from": {"$gte": start, "$lt": end}},
            {"src": 1, "dst": 1, "valid_from": 1}):
        when = _dt(edge.get("valid_from"))
        if when:
            key = (edge.get("src"), edge.get("dst"))
            old = out.get(key)
            if old is None or when < old:
                out[key] = when
    return out


async def _frame(db, bundle, year: int, start: datetime, end: datetime,
                 target: str) -> pd.DataFrame:
    labels = [d async for d in db["graph_labels"].find(
        {"target": TARGET, "as_of_year": year},
        {"label": 1, "src": 1, "dst": 1, "features": 1})]
    dates = await _pair_dates(db, start, end)
    rows = []
    y = []
    for doc in labels:
        when = dates.get((doc.get("src"), doc.get("dst")))
        if target == "h1":
            y.append(1 if when and when.month <= 6 else 0)
        else:
            y.append(1 if when and when.month >= 7 else 0)
        rows.append(doc.get("features") or {})
    frame = pd.DataFrame([
        [float(row.get(name, 0.0)) for name in FEATURES]
        for row in rows], columns=list(FEATURES))
    frame["src"] = [doc.get("src") for doc in labels]
    frame["dst"] = [doc.get("dst") for doc in labels]
    frame["y"] = y
    frame["score"] = np.asarray(predict_many(bundle, rows))
    frame["pair_rank"] = frame.groupby("dst")["pair_prior_contracts"].rank(
        pct=True, method="average")
    frame["score_rank"] = frame["score"].rank(pct=True, method="average")
    frame["repeat_rank"] = frame["pair_prior_contracts"].rank(
        pct=True, method="average")
    return frame


def _evaluate(frame: pd.DataFrame, col: str) -> dict:
    overall = _metrics(frame["y"], frame[col])
    overall["gate"] = _gate(overall)
    segments = []
    for dst, sub in frame.groupby("dst"):
        if len(sub) < MIN_N or int(sub["y"].sum()) < MIN_POS:
            continue
        m = _metrics(sub["y"], sub[col])
        m["name"] = dst
        m["gate"] = _gate(m)
        segments.append(m)
    return {
        "overall": overall,
        "segments_checked": len(segments),
        "segments_failed": sum(1 for row in segments if not row["gate"]),
        "failed_examples": [row["name"] for row in segments
                            if not row["gate"]][:8],
    }


async def main() -> None:
    db = get_db()
    active = await load_active_model(db)
    if not active:
        raise SystemExit("no active graph model")
    bundle = active["bundle"]
    f25 = await _frame(
        db, bundle, 2025, datetime(2025, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 1, 1, tzinfo=timezone.utc), "h2")
    f26 = await _frame(
        db, bundle, 2026, datetime(2026, 1, 1, tzinfo=timezone.utc),
        datetime(2027, 1, 1, tzinfo=timezone.utc), "h1")
    variants = {
        "model": "score",
        "score_rank": "score_rank",
        "pair_prior": "repeat_rank",
        "score_plus_pair_25": None,
        "score_plus_pair_50": None,
        "score_plus_pair_75": None,
    }
    for name, weight in (("score_plus_pair_25", 0.25),
                         ("score_plus_pair_50", 0.50),
                         ("score_plus_pair_75", 0.75)):
        for frame in (f25, f26):
            frame[name] = ((1.0 - weight) * frame["score_rank"]
                           + weight * frame["pair_rank"])
        variants[name] = name
    result = {
        "kind": "repeat_rank_experiment",
        "model_version": active.get("version"),
        "development": {name: _evaluate(f25, col)
                        for name, col in variants.items()},
        "heldout_2026H1": {name: _evaluate(f26, col)
                           for name, col in variants.items()},
        "note": ("2025H2 is developmental; 2026H1 is a held-out readout. "
                 "Diagnostic only; no artifact or promotion change."),
        "created_at": datetime.now(timezone.utc),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    await db["graph_label_runs"].insert_one(result)


if __name__ == "__main__":
    asyncio.run(main())
