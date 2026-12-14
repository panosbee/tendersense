"""Build temporal labels and run the contract-award baseline."""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone

from pymongo import UpdateOne

from backend.core.graph.labels import (
    LABELS_COLLECTION,
    RUNS_COLLECTION,
    TARGET,
    build_dataset,
    events_frame,
    to_docs,
    train_baseline,
)
from backend.db.mongo import get_db


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--years", default="2024,2025")
    args = parser.parse_args()
    db = get_db()
    q = {"relation": "AWARDED_CONTRACT_TO",
         "temporal_quality": "event",
         "valid_from": {"$gte": datetime(2018, 1, 1, tzinfo=timezone.utc)}}
    cursor = db["graph_edges"].find(
        q, {"src": 1, "dst": 1, "valid_from": 1, "properties": 1})
    if args.limit:
        cursor = cursor.limit(args.limit)
    rows = [doc async for doc in cursor]
    events = events_frame(rows)
    years = tuple(int(y.strip()) for y in args.years.split(",") if y.strip())
    dataset = build_dataset(events, years=years)
    metrics = {"events": int(len(events)), "label_rows": int(len(dataset)),
               "label_positive_rate": round(
                   float(dataset["label"].mean()), 6) if len(dataset) else None}
    if not args.build_only:
        metrics.update(train_baseline(dataset))
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    if not args.write:
        return
    if args.reset:
        await db[LABELS_COLLECTION].drop()
    await db[LABELS_COLLECTION].create_index("label_key", unique=True)
    docs = to_docs(dataset)
    for i in range(0, len(docs), 500):
        ops = [UpdateOne({"label_key": d["label_key"]},
                         {"$set": d, "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
                         upsert=True) for d in docs[i:i + 500]]
        await db[LABELS_COLLECTION].bulk_write(ops, ordered=False)
    await db[LABELS_COLLECTION].create_index("label_key", unique=True)
    await db[RUNS_COLLECTION].insert_one({
        **metrics, "target": TARGET, "created_at": datetime.now(timezone.utc),
        "dataset_version": "contract-labels-v1",
    })
    print(f"wrote labels={len(docs)}")


if __name__ == "__main__":
    asyncio.run(main())
