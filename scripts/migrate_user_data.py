"""Μεταφορά χρηστών (user doc + tenant data) μεταξύ μηχανημάτων.

Export (τοπικά):
    python -m scripts.migrate_user_data export --email panos@panos.gr --out storage/user_migration

Import (στον server):
    python -m scripts.migrate_user_data import --in storage/user_migration

Χρησιμοποιεί το ίδιο extended JSON roundtrip ($date/$oid) με το
export_dataset/import_dataset — idempotent (upsert ανά _id).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bson import ObjectId

from backend.db.mongo import close_client, get_db
from scripts.import_dataset import _from_extjson

USER_COLLECTIONS = [
    "users",
    "license_keys",
    "chat_sessions",
    "settings",
    "notifications",
    "agent_reports",
    "drafts",
    "catalogs",
    "catalog_profiles",
    "matches",
    "product_knowledge_documents",
    "ingestion_sessions",
]


def _default(v):
    if hasattr(v, "isoformat"):
        return {"$date": v.isoformat()}
    if isinstance(v, ObjectId):
        return {"$oid": str(v)}
    if isinstance(v, bytes):
        return {"$binary": v.hex()}
    return str(v)


async def _export(args: argparse.Namespace) -> int:
    db = get_db()
    email = args.email.strip().lower()
    u = await db.users.find_one({"email": email})
    if not u:
        print("Χρήστης δεν βρέθηκε:", email)
        return 1
    uid = u["_id"]
    out = Path(args.out) / f"user_{email.replace('@', '_at_')}"
    out.mkdir(parents=True, exist_ok=True)
    total = 0
    for coll in USER_COLLECTIONS:
        q = {"_id": uid} if coll == "users" else {"user_id": uid}
        path = out / f"{coll}.jsonl"
        n = 0
        with path.open("w", encoding="utf-8") as fh:
            async for doc in db[coll].find(q):
                fh.write(json.dumps(doc, ensure_ascii=False, default=_default) + "\n")
                n += 1
        if n:
            print(f"  {coll}: {n}")
        total += n
    print("exported:", total, "docs ->", out)
    await close_client()
    return 0


async def _import(args: argparse.Namespace) -> int:
    db = get_db()
    in_dir = Path(args.in_dir)
    dirs = [in_dir] if (in_dir / "users.jsonl").exists() else [d for d in in_dir.glob("user_*")]
    for d in dirs:
        for coll in USER_COLLECTIONS:
            path = d / f"{coll}.jsonl"
            if not path.exists():
                continue
            inserted = updated = 0
            for line in path.read_text(encoding="utf-8").splitlines():
                doc = _from_extjson(json.loads(line))
                oid = doc.get("_id")
                if isinstance(oid, str) and ObjectId.is_valid(oid):
                    doc["_id"] = ObjectId(oid)
                res = await db[coll].update_one(
                    {"_id": doc["_id"]}, {"$set": doc}, upsert=True
                )
                if res.upserted_id is not None:
                    inserted += 1
                elif res.modified_count:
                    updated += 1
            print(f"  {coll}: inserted={inserted} updated={updated}")
    print("user import complete")
    await close_client()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    pe = sub.add_parser("export")
    pe.add_argument("--email", required=True)
    pe.add_argument("--out", default="storage/user_migration")
    pi = sub.add_parser("import")
    pi.add_argument("--in", dest="in_dir", default="storage/user_migration")
    args = parser.parse_args()
    if args.cmd == "export":
        return asyncio.run(_export(args))
    return asyncio.run(_import(args))


if __name__ == "__main__":
    sys.exit(main())
