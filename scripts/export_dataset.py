"""Εξαγωγή των dataset collections σε gzip JSONL — για μεταφορά στον server.

Χρήση:
    python -m scripts.export_dataset --out storage/dataset_export

Βγάζει ένα .jsonl.gz ανά collection: tenders, kimdis_contracts,
kimdis_payments, kimdis_auctions, awards. Οι bi_* views ΔΕΝ εξάγονται —
ανακατασκευάζονται στον server με το ημερήσιο bi_compute job (2 λεπτά).
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import bson

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.db.mongo import close_client, get_db

COLLECTIONS = (
    "tenders",
    "kimdis_contracts",
    "kimdis_payments",
    "kimdis_auctions",
    "awards",
)


def _default(v):
    # MongoDB extended JSON roundtrip: το import_dataset μετατρέπει πίσω
    # σε BSON date/ObjectId — αλλιώς τα dates θα γίνονταν strings και τα
    # BI views (συγκρίσεις ημερομηνιών) θα έσπαγαν.
    if hasattr(v, "isoformat"):
        return {"$date": v.isoformat()}
    if isinstance(v, bson.ObjectId):
        return {"$oid": str(v)}
    raise TypeError(f"not serializable: {type(v)}")


async def run(args: argparse.Namespace) -> int:
    db = get_db()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    summary = {}
    for coll in COLLECTIONS:
        count = await db[coll].count_documents({})
        if count == 0:
            print(f"  {coll}: 0 docs — skip")
            continue
        path = out_dir / f"{coll}.jsonl.gz"
        written = 0
        with gzip.open(path, "wt", encoding="utf-8", compresslevel=6) as fh:
            cursor = db[coll].find({})
            async for doc in cursor:
                fh.write(json.dumps(doc, ensure_ascii=False, default=_default) + "\n")
                written += 1
        print(f"  {coll}: {written} docs -> {path.name} ({path.stat().st_size/1024/1024:.1f} MB)")
        summary[coll] = written

    # Manifest
    manifest = {
        "exported_at": stamp,
        "collections": summary,
        "source": "tendersense local",
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\nExport complete. Μεταφορά: scp -r {out_dir} hetzner:/tmp/dataset_export")
    await close_client()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="storage/dataset_export")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
