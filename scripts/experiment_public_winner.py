"""Public-data winner propensity prototype.

Each KIMDIS contract is one winner event. One negative company is sampled
from the same CPV division (fallback: any active company). Features use only
contracts before the target year. Train 2024; calibrate 2025H1; test 2025H2
and 2026H1. Diagnostic only.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.db.mongo import get_db

FEATS = [
    "c_count", "c_value", "c_auths", "c_cpv_count",
    "a_count", "a_value", "a_companies", "a_cpv_count",
    "pair_count", "pair_value", "pair_share",
    "cpv_overlap", "cpv_jaccard", "is_new_pair",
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


async def _events(db):
    rows = []
    async for e in db["graph_edges"].find(
            {"relation": "AWARDED_CONTRACT_TO",
             "valid_from": {"$gte": datetime(2019, 1, 1, tzinfo=timezone.utc)}},
            {"src": 1, "dst": 1, "valid_from": 1, "source_id": 1, "properties": 1}):
        when = _dt(e.get("valid_from"))
        if not when:
            continue
        props = e.get("properties") or {}
        cpvs = props.get("cpvs") or []
        cpv2 = str(cpvs[0])[:2] if cpvs else "unknown"
        rows.append({"src": e.get("src"), "dst": e.get("dst"),
                     "year": when.year, "when": when, "cpv2": cpv2,
                     "event": e.get("source_id") or e.get("edge_key"),
                     "value": float(props.get("value_eur") or 0)})
    return pd.DataFrame(rows)


def _year_frame(events, year):
    prior = events[events["year"] < year]
    pos = events[events["year"] == year]
    c_count = defaultdict(int); c_value = defaultdict(float)
    a_count = defaultdict(int); a_value = defaultdict(float)
    pair_count = defaultdict(int); pair_value = defaultdict(float)
    c_auths = defaultdict(set); c_cpvs = defaultdict(set); a_cpvs = defaultdict(set)
    a_companies = defaultdict(set); cpv_companies = defaultdict(set)
    for row in prior.itertuples(index=False):
        c_count[row.src] += 1; c_value[row.src] += row.value
        a_count[row.dst] += 1; a_value[row.dst] += row.value
        pair_count[(row.src, row.dst)] += 1
        pair_value[(row.src, row.dst)] += row.value
        c_auths[row.src].add(row.dst); a_companies[row.dst].add(row.src)
        if row.cpv2 != "unknown":
            c_cpvs[row.src].add(row.cpv2); a_cpvs[row.dst].add(row.cpv2)
            cpv_companies[row.cpv2].add(row.src)
    all_companies = sorted(c_count)
    rng = random.Random(202600 + year)
    rows = []
    for row in pos.itertuples(index=False):
        negative = None
        pool = sorted(cpv_companies.get(row.cpv2, set()) - {row.src})
        if pool:
            negative = pool[rng.randrange(len(pool))]
        elif all_companies:
            negative = all_companies[rng.randrange(len(all_companies))]
        if not negative or negative == row.src:
            continue
        for company, y in ((row.src, 1), (negative, 0)):
            cset = c_cpvs.get(company, set())
            aset = a_cpvs.get(row.dst, set())
            union = cset | aset
            pair = pair_count.get((company, row.dst), 0)
            rows.append({
                "event": row.event, "authority": row.dst, "y": y,
                "c_count": c_count[company], "c_value": c_value[company],
                "c_auths": len(c_auths[company]), "c_cpv_count": len(cset),
                "a_count": a_count[row.dst], "a_value": a_value[row.dst],
                "a_companies": len(a_companies[row.dst]),
                "a_cpv_count": len(aset),
                "pair_count": pair, "pair_value": pair_value.get((company, row.dst), 0.0),
                "pair_share": pair / a_count[row.dst] if a_count[row.dst] else 0.0,
                "cpv_overlap": len(cset & {row.cpv2}),
                "cpv_jaccard": len(cset & aset) / len(union) if union else 0.0,
                "is_new_pair": 1.0 if pair == 0 else 0.0,
                "when": row.when,
            })
    return pd.DataFrame(rows)


def _segments(frame, col):
    rows = []
    for authority, sub in frame.groupby("authority"):
        if len(sub) < 100:
            continue
        m = _metrics(sub, col)
        m["authority"] = authority
        rows.append(m)
    rows.sort(key=lambda x: x["top1_event_accuracy"])
    return {
        "checked": len(rows),
        "below_60pct": sum(1 for x in rows if x["top1_event_accuracy"] < 0.60),
        "below_70pct": sum(1 for x in rows if x["top1_event_accuracy"] < 0.70),
        "worst": rows[:8],
        "best": rows[-5:],
    }


def _metrics(frame, col):
    y = frame["y"].to_numpy(); score = frame[col].to_numpy()
    prev = float(y.mean())
    # top-1 per event
    top = frame.loc[frame.groupby("event")[col].idxmax()]
    return {
        "n": int(len(y)), "positives": int(y.sum()),
        "prevalence": round(prev, 6),
        "pr_auc": round(float(average_precision_score(y, score)), 6),
        "brier": round(float(brier_score_loss(y, np.clip(score, 0, 1))), 6),
        "top1_event_accuracy": round(float(top["y"].mean()), 6),
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    db = get_db()
    events = await _events(db)
    if not args.full:
        events = events.sample(frac=0.15, random_state=42).reset_index(drop=True)
    frames = {y: _year_frame(events, y) for y in (2024, 2025, 2026)}
    train = frames[2024]
    f25 = frames[2025]
    f26 = frames[2026]
    f25h1 = f25[f25["when"].dt.month <= 6].copy()
    f25h2 = f25[f25["when"].dt.month >= 7].copy()
    f26h1 = f26[f26["when"].dt.month <= 6].copy()
    model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, C=0.5, random_state=42))
    model.fit(train[FEATS], train["y"])
    raw_cal = model.predict_proba(f25h1[FEATS])[:, 1]
    cal = LogisticRegression(max_iter=1000)
    cal.fit(raw_cal.reshape(-1, 1), f25h1["y"])
    for frame in (f25h2, f26h1):
        frame["score"] = cal.predict_proba(
            model.predict_proba(frame[FEATS])[:, 1].reshape(-1, 1))[:, 1]
    out = {"kind": "public_winner_experiment", "train": "2024",
           "calibration": "2025H1", "test": "2025H2 + 2026H1",
           "events": {str(y): len(frames[y]) for y in frames},
           "sample": "full" if args.full else "15pct",
           "2025H2": _metrics(f25h2, "score"),
           "2026H1": _metrics(f26h1, "score"),
           "segments_2026H1": _segments(f26h1, "score"),
           "note": "Proxy winner propensity, not a personal bid-win probability.",
           "created_at": datetime.now(timezone.utc)}
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    await db["graph_label_runs"].insert_one(out)


if __name__ == "__main__":
    asyncio.run(main())
