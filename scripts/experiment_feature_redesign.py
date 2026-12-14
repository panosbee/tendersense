"""Feature redesign experiment for the contract-link ranker.

Adds within-authority history features (pair rank/share, recency, tenure,
authority concentration/activity) and tests a time split:
train 2024, calibrate 2025H1, test 2025H2 + 2026H1.
"""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.core.graph.labels import FEATURES, TARGET
from backend.core.graph.model import load_active_model, predict_many
from backend.db.mongo import get_db

MIN_N = 200
MIN_POS = 20
NEW_FEATURES = [
    "pair_rank_authority", "pair_share_company", "pair_share_authority",
    "pair_recency_weighted", "pair_tenure_years", "pair_activity_365",
    "company_activity_365", "authority_activity_365",
    "authority_top1_share", "authority_hhi",
]


def _dt(v):
    if isinstance(v, datetime):
        return v
    if v:
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _metrics(y, score):
    y = np.asarray(y); score = np.asarray(score)
    prev = float(y.mean()) if len(y) else 0.0
    k = max(1, int(len(y) * 0.10))
    top = y[np.argsort(-score)[:k]]
    return {
        "n": int(len(y)), "positives": int(y.sum()),
        "prevalence": round(prev, 6),
        "pr_auc": round(float(__import__("sklearn.metrics", fromlist=["average_precision_score"]).average_precision_score(y, score)), 6),
        "lift_at_10pct": round(float(top.mean() / prev), 3) if prev else None,
        "brier": round(float(__import__("sklearn.metrics", fromlist=["brier_score_loss"]).brier_score_loss(y, np.clip(score, 0, 1))), 6),
        "constant_brier": round(float(__import__("sklearn.metrics", fromlist=["brier_score_loss"]).brier_score_loss(y, np.full(len(y), prev))), 6),
    }


def _segments(frame, col):
    out = []
    for _, sub in frame.groupby("dst"):
        if len(sub) < MIN_N or int(sub["y"].sum()) < MIN_POS:
            continue
        m = _metrics(sub["y"], sub[col])
        m["name"] = sub["dst"].iloc[0]
        m["rank_gate"] = bool(m["pr_auc"] > m["prevalence"] and (m["lift_at_10pct"] or 0) >= 1.2)
        m["brier_gate"] = bool(m["brier"] < m["constant_brier"])
        out.append(m)
    return out


async def _labels(db, year):
    return [d async for d in db["graph_labels"].find(
        {"target": TARGET, "as_of_year": year},
        {"label": 1, "src": 1, "dst": 1, "features": 1})]


async def _events(db):
    rows = []
    async for e in db["graph_edges"].find(
            {"relation": "AWARDED_CONTRACT_TO",
             "valid_from": {"$gte": datetime(2019, 1, 1, tzinfo=timezone.utc)}},
            {"src": 1, "dst": 1, "valid_from": 1, "properties": 1}):
        when = _dt(e.get("valid_from"))
        if not when:
            continue
        props = e.get("properties") or {}
        rows.append({"src": e.get("src"), "dst": e.get("dst"),
                     "year": when.year, "when": when,
                     "value": float(props.get("value_eur") or 0)})
    return pd.DataFrame(rows)


def _history_features(hist, labels, year):
    pair = defaultdict(lambda: [0, 0.0])
    comp = defaultdict(int)
    auth = defaultdict(int)
    first = {}
    last = {}
    recent = defaultdict(int)
    comp_recent = defaultdict(int)
    auth_recent = defaultdict(int)
    auth_top = defaultdict(lambda: defaultdict(int))
    cutoff = datetime(year, 1, 1, tzinfo=timezone.utc)
    for row in hist.itertuples(index=False):
        key = (row.src, row.dst)
        pair[key][0] += 1
        pair[key][1] += row.value
        comp[row.src] += 1
        auth[row.dst] += 1
        auth_top[row.dst][row.src] += 1
        first[key] = min(first.get(key, row.when), row.when)
        last[key] = max(last.get(key, row.when), row.when)
        age = (cutoff - row.when).days
        if 0 <= age <= 365:
            recent[key] += 1
            comp_recent[row.src] += 1
            auth_recent[row.dst] += 1
    pair_rank = {}
    for authority, counts in auth_top.items():
        ordered = sorted(counts.values(), reverse=True)
        total = sum(ordered)
        n = len(ordered)
        for company, count in counts.items():
            pair_rank[(company, authority)] = (
                sum(1 for x in ordered if x > count) + 1) / max(1, n)
    auth_top_share = {a: (max(v.values()) / sum(v.values()))
                      for a, v in auth_top.items()}
    auth_hhi = {a: sum((x / sum(v.values())) ** 2 for x in v.values())
                for a, v in auth_top.items()}
    out = []
    for d in labels:
        src, dst = d.get("src"), d.get("dst")
        p = pair.get((src, dst), [0, 0.0])
        f = d.get("features") or {}
        days_since = (cutoff - last[(src, dst)]).days if (src, dst) in last else 9999
        out.append({
            "src": src, "dst": dst,
            **{name: float(f.get(name, 0.0)) for name in FEATURES},
            "pair_rank_authority": float(pair_rank.get((src, dst), 1.0)),
            "pair_share_company": p[0] / comp[src] if comp[src] else 0.0,
            "pair_share_authority": p[0] / auth[dst] if auth[dst] else 0.0,
            "pair_recency_weighted": float(recent[(src, dst)]),
            "pair_tenure_years": max(0.0, (last.get((src, dst), cutoff) - first.get((src, dst), cutoff)).days / 365.0),
            "pair_activity_365": float(recent[(src, dst)]),
            "company_activity_365": float(comp_recent[src]),
            "authority_activity_365": float(auth_recent[dst]),
            "authority_top1_share": float(auth_top_share.get(dst, 0.0)),
            "authority_hhi": float(auth_hhi.get(dst, 0.0)),
            "days_since_pair": float(min(days_since, 9999)),
        })
    return pd.DataFrame(out)


async def main():
    db = get_db(); active = await load_active_model(db)
    if not active: raise SystemExit("no active model")
    labels = {y: await _labels(db, y) for y in (2024, 2025, 2026)}
    events = await _events(db)
    for y in (2024, 2025, 2026):
        hist = events[events["year"] < y]
        labels[y] = _history_features(hist, labels[y], y)
        labels[y]["label"] = [int(d.get("label") or 0) for d in await _labels(db, y)]
        # contractor labels for 2024; h1/h2 target only for test frames below
    # rebuild targets for 2025/2026 using dates
    async def dates(year):
        out = {}
        async for e in db["graph_edges"].find(
                {"relation": "AWARDED_CONTRACT_TO",
                 "valid_from": {"$gte": datetime(year, 1, 1, tzinfo=timezone.utc),
                                "$lt": datetime(year + 1, 1, 1, tzinfo=timezone.utc)}},
                {"src": 1, "dst": 1, "valid_from": 1}):
            w = _dt(e.get("valid_from"))
            if w:
                k = (e.get("src"), e.get("dst"))
                out[k] = min(out.get(k, w), w)
        return out
    d25, d26 = await dates(2025), await dates(2026)
    raw25 = await _labels(db, 2025); raw26 = await _labels(db, 2026)
    def targets(raw, dates_map, col):
        out = []
        for d in raw:
            w = dates_map.get((d.get("src"), d.get("dst")))
            out.append(1 if w and (w.month <= 6 if col == "h1" else w.month >= 7) else 0)
        return out
    labels[2025]["target"] = targets(raw25, d25, "h1")
    labels[2026]["target"] = targets(raw26, d26, "h1")
    # 2024 train target label; 2025H2 test target
    train = labels[2024].copy(); train["y"] = train["label"]
    test25 = labels[2025].copy(); test25["y"] = targets(raw25, d25, "h2")
    test26 = labels[2026].copy(); test26["y"] = labels[2026]["target"]
    for frame in (train, test25, test26):
        frame["active"] = np.asarray(predict_many(
            active["bundle"], frame.to_dict("records")))
    model = make_pipeline(
        StandardScaler(),
        LogisticRegression(max_iter=2000, C=0.5, random_state=42))
    model.fit(train[FEATURES + NEW_FEATURES], train["y"])
    result = {"kind": "feature_redesign_experiment", "model_version": active.get("version"),
              "train": "2024", "calibration": "2025H2 (diagnostic only)",
              "features": FEATURES + NEW_FEATURES, "created_at": datetime.now(timezone.utc)}
    for name, frame in (("2025H2", test25), ("2026H1", test26)):
        frame["new"] = model.predict_proba(frame[FEATURES + NEW_FEATURES])[:, 1]
        # Do not calibrate on the test period; report raw new score; use active as ref.
        for col in ("active", "new"):
            m = _metrics(frame["y"], frame[col]); seg = _segments(frame, col)
            result[name + "_" + col] = {**m, "segments_checked": len(seg),
                "segments_brier_failed": sum(1 for x in seg if not x["brier_gate"]),
                "segments_rank_failed": sum(1 for x in seg if not x["rank_gate"])}
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    await db["graph_label_runs"].insert_one(result)


if __name__ == "__main__":
    asyncio.run(main())
