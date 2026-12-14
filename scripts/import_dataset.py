"""Εισαγωγή dataset export (gzip JSONL) στη Mongo — για τον server.

Χρήση (στον server, με το venv του TenderSense ενεργό):
    python -m scripts.import_dataset --in /tmp/dataset_export

Διαβάζει το manifest.json και εισάγει όσες collections βρει. Upsert με
βάση το _id (idempotent — μπορείς να το τρέξεις ξανά με ασφάλεια).
Μετά την εισαγωγή, τρέξε το bi_compute για να γεμίσουν τα views:
    python -c "import asyncio; from backend.core.bi import sweep_bi_compute; asyncio.run(sweep_bi_compute())"
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.db.mongo import close_client, get_db

_BATCH = 500


def _from_extjson(obj):
    """Μετατροπή extended JSON markers ($date/$oid) σε BSON types (αναδρομικά)."""
    if isinstance(obj, dict):
        if set(obj.keys()) == {"$date"}:
            from datetime import datetime

            return datetime.fromisoformat(str(obj["$date"]))
        if set(obj.keys()) == {"$oid"}:
            from bson import ObjectId

            return ObjectId(str(obj["$oid"]))
        return {k: _from_extjson(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_from_extjson(v) for v in obj]
    return obj


async def run(args: argparse.Namespace) -> int:
    db = get_db()
    in_dir = Path(args.in_dir)
    manifest_path = in_dir / "manifest.json"
    collections = [
        p.stem.replace(".jsonl", "")
        for p in in_dir.glob("*.jsonl.gz")
    ]
    if not collections:
        print("Δεν βρέθηκαν .jsonl.gz αρχεία στο", in_dir)
        return 1

    for coll in collections:
        path = in_dir / f"{coll}.jsonl.gz"
        inserted = 0
        updated = 0
        batch = []
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                doc = json.loads(line)
                batch.append(doc)
                if len(batch) >= _BATCH:
                    i, u = await _upsert_batch(db, coll, batch)
                    inserted += i
                    updated += u
                    batch = []
            if batch:
                i, u = await _upsert_batch(db, coll, batch)
                inserted += i
                updated += u
        print(f"  {coll}: inserted={inserted} updated={updated}")
    print("\nImport complete.")
    if manifest_path.exists():
        print("Manifest:", manifest_path.read_text(encoding="utf-8")[:200])
    await close_client()
    return 0


async def _upsert_batch(db, coll: str, docs: list[dict]) -> tuple[int, int]:
    inserted = 0
    updated = 0
    for doc in docs:
        doc = _from_extjson(doc)
        oid = doc.get("_id")
        if not oid:
            continue
        from bson import ObjectId

        if isinstance(oid, str) and ObjectId.is_valid(oid):
            doc["_id"] = ObjectId(oid)
        res = await db[coll].update_one(
            {"_id": doc["_id"]},
            {"$set": doc},
            upsert=True,
        )
        if res.upserted_id is not None:
            inserted += 1
        elif res.modified_count:
            updated += 1
    return inserted, updated


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--in", dest="in_dir", default="/tmp/dataset_export")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
