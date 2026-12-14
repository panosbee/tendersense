"""Backfill structured entities (amount/date από δομημένα πεδία) για documents
που έχουν ήδη περάσει από NER. Idempotent upsert — τρέχει με το isolated venv:

    /opt/ts-ner-bench/venv/bin/python scripts/ingest_structured_entities.py
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from pymongo import MongoClient, UpdateOne  # noqa: E402

from scripts.ner_extract_worker import (  # noqa: E402
    CORPUS_SPECS,
    ENV_FILE,
    STRUCTURED_FIELDS,
    _load_env,
    _structured_entities,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", type=int, default=500)
    args = parser.parse_args()

    _load_env(ENV_FILE)
    db = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27019"))[
        os.environ.get("MONGO_DB_NAME", "tendersense")]

    for kind, fields in STRUCTURED_FIELDS.items():
        spec = CORPUS_SPECS[kind]
        id_field = spec["id_field"]
        query = {"ner_extracted_at": {"$exists": True, "$ne": None}}
        for field, _ in fields:
            query.setdefault("$or", []).append({field: {"$ne": None}})
        cursor = db[spec["mongo"]].find(
            query, {"_id": 1, id_field: 1, **{f: 1 for f, _ in fields}},
        ).batch_size(args.batch)
        ops: list[UpdateOne] = []
        total_docs = total_ops = 0
        t0 = time.perf_counter()
        for doc in cursor:
            source_id = str(doc.get(id_field) or doc["_id"])
            for ent in _structured_entities(kind, doc):
                key = {"doc_kind": kind, "source_id": source_id,
                       "entity_type": ent["label"], "extractor": "structured",
                       "normalized": ent["text"].lower()}
                ops.append(UpdateOne(key, {"$set": {
                    **key, "doc_id": doc["_id"], "text": ent["text"],
                    "value": ent["value"], "score": 1.0, "model": None,
                    "extracted_at": datetime.now(timezone.utc),
                }}, upsert=True))
            total_docs += 1
            if len(ops) >= 2000:
                db["market_entities"].bulk_write(ops, ordered=False)
                total_ops += len(ops)
                ops = []
        if ops:
            db["market_entities"].bulk_write(ops, ordered=False)
            total_ops += len(ops)
        print(f"[structured] {kind}: docs={total_docs} upserts={total_ops} "
              f"({time.perf_counter() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
