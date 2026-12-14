"""Segment validation for the active unified-graph contract-link model.

Read-only: evaluates the current artifact on 2026H1 labels without refitting.
Reports overall and per-authority/per-company/per-prior-history metrics so a
single aggregate Brier/PR-AUC cannot hide a weak segment.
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
        "mean_score": round(float(score.mean()), 6),
        "calibration_gap": round(float(score.mean() - prevalence), 6),
    }


def _gate(metrics: dict) -> dict:
    passed = bool(
        metrics["n"] >= MIN_N
        and metrics["positives"] >= MIN_POS
        and metrics["brier"] < metrics["constant_brier"]
        and metrics["pr_auc"] > metrics["prevalence"]
        and (metrics["lift_at_10pct"] or 0) >= 1.2
    )
    return {"passed": passed}


async def main() -> None:
    db = get_db()
    active = await load_active_model(db)
    if not active:
        raise SystemExit("no active graph model")
    bundle = active["bundle"]
    labels = [d async for d in db["graph_labels"].find(
        {"target": TARGET, "as_of_year": 2026},
        {"label": 1, "src": 1, "dst": 1, "features": 1})]
    if not labels:
        raise SystemExit("no 2026 labels")

    pair_dates: dict[tuple[str, str], list[datetime]] = defaultdict(list)
    pair_cpv: dict[tuple[str, str], str] = {}
    async for edge in db["graph_edges"].find(
            {"relation": "AWARDED_CONTRACT_TO",
             "valid_from": {"$gte": datetime(2026, 1, 1, tzinfo=timezone.utc),
                            "$lt": datetime(2027, 1, 1, tzinfo=timezone.utc)}},
            {"src": 1, "dst": 1, "valid_from": 1, "properties.cpvs": 1}):
        when = _dt(edge.get("valid_from"))
        if not when:
            continue
        pair = (edge.get("src"), edge.get("dst"))
        pair_dates[pair].append(when)
        cpvs = (edge.get("properties") or {}).get("cpvs") or []
        if cpvs and pair not in pair_cpv:
            pair_cpv[pair] = str(cpvs[0])[:2]

    rows: list[dict] = []
    for doc in labels:
        pair = (doc.get("src"), doc.get("dst"))
        dates = pair_dates.get(pair, [])
        when = min(dates) if dates else None
        h1 = 1 if when and when.month <= 6 else 0
        features = doc.get("features") or {}
        rows.append({
            "src": doc.get("src"),
            "dst": doc.get("dst"),
            "h1": h1,
            "cpv_division": pair_cpv.get(pair, "unknown"),
            **{name: float(features.get(name, 0.0)) for name in FEATURES},
        })

    frame = pd.DataFrame(rows)
    feature_frame = frame[list(FEATURES)]
    raw = bundle["base"].predict_proba(feature_frame)[:, 1]
    calibrated = np.asarray(predict_many(bundle, rows))
    frame["raw"] = raw
    frame["score"] = calibrated

    overall = _metrics(frame["h1"], frame["score"])
    overall["constant_brier"] = round(
        float(brier_score_loss(frame["h1"], np.full(len(frame), overall["prevalence"]))), 6)
    overall["gate"] = _gate(overall)

    segments: dict[str, list[dict]] = {
        "authority": [], "company": [], "prior_contracts": [], "cpv_division": [],
        "new_pair": [],
    }

    def add(kind: str, name: str, mask) -> None:
        sub = frame[mask]
        if len(sub) < MIN_N or int(sub["h1"].sum()) < MIN_POS:
            return
        m = _metrics(sub["h1"], sub["score"])
        m["name"] = name
        m["gate"] = _gate(m)
        segments[kind].append(m)

    for dst, sub in frame.groupby("dst"):
        if len(sub) >= MIN_N:
            add("authority", str(dst), frame["dst"] == dst)
    for src, sub in frame.groupby("src"):
        if len(sub) >= MIN_N:
            add("company", str(src), frame["src"] == src)
    for name, mask in (
        ("0", frame["company_prior_contracts"] <= 0),
        ("1-5", frame["company_prior_contracts"].between(1, 5)),
        ("6-20", frame["company_prior_contracts"].between(6, 20)),
        ("21+", frame["company_prior_contracts"] > 20),
    ):
        add("prior_contracts", name, mask)
    for name, mask in (("new_pair", frame["is_new_pair"] >= 1),
                       ("existing_pair", frame["is_new_pair"] < 1)):
        add("new_pair", name, mask)
    for cpv, sub in frame.groupby("cpv_division"):
        if cpv != "unknown" and len(sub) >= MIN_N:
            add("cpv_division", str(cpv), frame["cpv_division"] == cpv)

    for kind in segments:
        segments[kind].sort(key=lambda x: -x["n"])

    result = {
        "kind": "segment_validation",
        "target": TARGET,
        "model_version": active.get("version"),
        "period": "2026H1",
        "overall": overall,
        "segments": segments,
        "min_n": MIN_N,
        "min_pos": MIN_POS,
        "note": ("Read-only segment validation on 2026H1 labels; not a "
                 "production probability and not a promotion gate."),
        "created_at": datetime.now(timezone.utc),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    await db["graph_label_runs"].insert_one(result)


if __name__ == "__main__":
    asyncio.run(main())
