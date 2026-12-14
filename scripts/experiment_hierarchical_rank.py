"""Time-split experiment: authority prior + within-authority pair ranker.

No production artifact is changed. Train the pair ranker on 2025H1, test on
2025H2 (development) and 2026H1 (held-out). Authority/company rates use only
prior labels.
"""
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

from backend.core.graph.labels import FEATURES, TARGET
from backend.core.graph.model import load_active_model, predict_many
from backend.db.mongo import get_db

MIN_N = 200
MIN_POS = 20
PAIR_FEATURES = [
    "pair_prior_contracts", "pair_prior_value", "pair_recency_years",
    "pair_share", "company_prior_contracts", "company_prior_value",
    "company_prior_authorities", "company_cpv_count", "cpv_overlap_count",
    "cpv_jaccard", "is_new_pair", "authority_cpv_count",
]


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


def _rank_gate(m: dict) -> bool:
    return bool(m["n"] >= MIN_N and m["positives"] >= MIN_POS
                and m["pr_auc"] > m["prevalence"]
                and (m["lift_at_10pct"] or 0) >= 1.2)


async def _dates(db, year: int) -> dict:
    out = {}
    async for edge in db["graph_edges"].find(
            {"relation": "AWARDED_CONTRACT_TO",
             "valid_from": {"$gte": datetime(year, 1, 1, tzinfo=timezone.utc),
                            "$lt": datetime(year + 1, 1, 1, tzinfo=timezone.utc)}},
            {"src": 1, "dst": 1, "valid_from": 1}):
        when = _dt(edge.get("valid_from"))
        if when:
            key = (edge.get("src"), edge.get("dst"))
            old = out.get(key)
            if old is None or when < old:
                out[key] = when
    return out


async def _labels(db, year: int) -> list[dict]:
    return [d async for d in db["graph_labels"].find(
        {"target": TARGET, "as_of_year": year},
        {"label": 1, "src": 1, "dst": 1, "features": 1})]


def _rates(labels: list[dict]) -> tuple[dict, dict, float]:
    global_pos = sum(int(d.get("label") or 0) for d in labels)
    global_n = len(labels)
    global_rate = global_pos / global_n if global_n else 0.0
    auth: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    comp: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for d in labels:
        y = int(d.get("label") or 0)
        auth[d.get("dst")][0] += y
        auth[d.get("dst")][1] += 1
        comp[d.get("src")][0] += y
        comp[d.get("src")][1] += 1
    def smooth(rows):
        return {k: (p + 5.0 * global_rate) / (n + 5.0)
                for k, (p, n) in rows.items()}
    return smooth(auth), smooth(comp), global_rate


def _build_frame(labels, dates, target, auth_rate, comp_rate, global_rate):
    rows = []
    for d in labels:
        when = dates.get((d.get("src"), d.get("dst")))
        y = 1 if when and (when.month <= 6 if target == "h1" else when.month >= 7) else 0
        f = d.get("features") or {}
        rows.append({
            "src": d.get("src"), "dst": d.get("dst"), "y": y,
            **{name: float(f.get(name, 0.0)) for name in FEATURES},
            "authority_prior_rate": auth_rate.get(d.get("dst"), global_rate),
            "company_prior_rate": comp_rate.get(d.get("src"), global_rate),
        })
    return pd.DataFrame(rows)


def _segments(frame, score_col):
    rows = []
    for dst, sub in frame.groupby("dst"):
        if len(sub) < MIN_N or int(sub["y"].sum()) < MIN_POS:
            continue
        m = _metrics(sub["y"], sub[score_col])
        m["name"] = dst
        m["gate"] = _rank_gate(m)
        rows.append(m)
    return rows


async def main() -> None:
    db = get_db()
    active = await load_active_model(db)
    if not active:
        raise SystemExit("no active graph model")
    bundle = active["bundle"]
    labels = {year: await _labels(db, year) for year in (2024, 2025, 2026)}
    dates = {year: await _dates(db, year) for year in (2025, 2026)}
    auth24, comp24, glob24 = _rates(labels[2024])
    auth25, comp25, glob25 = _rates(labels[2024] + labels[2025])
    f25 = _build_frame(labels[2025], dates[2025], "h2", auth24, comp24, glob24)
    f26 = _build_frame(labels[2026], dates[2026], "h1", auth25, comp25, glob25)
    # Training rows are 2025H1; target uses 2025 contract dates.
    train_dates = await _dates(db, 2025)
    f25_train = _build_frame(labels[2025], train_dates, "h1",
                             auth24, comp24, glob24)
    train = f25_train[f25_train["y"].isin([0, 1])]
    model = make_pipeline(
        StandardScaler(),
        LogisticRegression(max_iter=2000, C=0.3, random_state=42))
    model.fit(train[PAIR_FEATURES + ["authority_prior_rate", "company_prior_rate"]],
              train["y"])
    for frame in (f25, f26):
        frame["active"] = np.asarray(predict_many(bundle, frame.to_dict("records")))
        frame["pair_model"] = model.predict_proba(
            frame[PAIR_FEATURES + ["authority_prior_rate", "company_prior_rate"]])[:, 1]
        frame["pair_within_rank"] = frame.groupby("dst")["pair_model"].rank(
            pct=True, method="average")
        frame["authority_rank"] = frame["authority_prior_rate"].rank(
            pct=True, method="average")
        frame["hierarchical"] = (0.5 * frame["authority_rank"]
                                 + 0.5 * frame["pair_within_rank"])
    result = {
        "kind": "hierarchical_rank_experiment",
        "model_version": active.get("version"),
        "train_period": "2025H1",
        "development": {},
        "heldout_2026H1": {},
        "note": ("Diagnostic only. Pair model trained on 2025H1; 2025H2 is "
                 "development and 2026H1 is held out. No artifact change."),
        "created_at": datetime.now(timezone.utc),
    }
    for name, frame in (("development", f25), ("heldout_2026H1", f26)):
        for col in ("active", "pair_model", "pair_within_rank",
                    "authority_rank", "hierarchical"):
            m = _metrics(frame["y"], frame[col])
            m["gate"] = _rank_gate(m)
            seg = _segments(frame, col)
            result[name][col] = {
                **m, "segments_checked": len(seg),
                "segments_failed": sum(1 for x in seg if not x["gate"]),
            }
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    await db["graph_label_runs"].insert_one(result)


if __name__ == "__main__":
    asyncio.run(main())
