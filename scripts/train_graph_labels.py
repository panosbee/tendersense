"""Train/calibrate the contract-award baseline from stored labels."""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone

import pandas as pd

from backend.core.graph.labels import (
    FEATURES,
    RUNS_COLLECTION,
    TARGET,
    TRAIN_YEAR,
    TEST_YEAR,
    train_baseline,
)
from backend.db.mongo import get_db


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    db = get_db()
    cursor = db["graph_labels"].find(
        {"target": TARGET, "as_of_year": {"$in": [TRAIN_YEAR, TEST_YEAR]}},
        {"label": 1, "as_of_year": 1, "features": 1})
    rows = [doc async for doc in cursor]
    if not rows:
        raise SystemExit("no labels found")
    dataset = pd.DataFrame([
        {"label": d["label"], "as_of_year": d["as_of_year"],
         **{f: (d.get("features") or {}).get(f, 0.0) for f in FEATURES}}
        for d in rows
    ])
    metrics = train_baseline(dataset)
    metrics["label_rows"] = len(dataset)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    if args.write:
        await db[RUNS_COLLECTION].insert_one({
            **metrics, "target": TARGET,
            "created_at": datetime.now(timezone.utc),
            "dataset_version": "contract-labels-v1",
        })
        print("wrote run")


if __name__ == "__main__":
    asyncio.run(main())
