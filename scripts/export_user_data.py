"""Export real user data for production migration/backups.

The export is tenant-scoped and intentionally does not fabricate data.
It writes JSONL files that can be imported into another MongoDB with matching
schema/version.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bson import ObjectId

from backend.db.mongo import close_client, get_db
from scripts.user_resolver import add_user_email_argument, resolve_user_id

COLLECTION_FILTERS: dict[str, str] = {
    "catalogs": "user_id",
    "catalog_profiles": "user_id",
    "ingestion_sessions": "user_id",
    "matches": "user_id",
    "drafts": "user_id",
    "agent_reports": "user_id",
    "product_knowledge_documents": "user_id",
    "notifications": "user_id",
    "settings": "user_id",
}


def _json_default(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return {"$oid": str(value)}
    if isinstance(value, datetime):
        return {"$date": value.isoformat()}
    return str(value)


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


async def _write_collection(out_dir: Path, collection: str, user_id: ObjectId) -> int:
    db = get_db()
    field = COLLECTION_FILTERS[collection]
    query: dict[str, Any] = {field: user_id}
    path = out_dir / f"{collection}.jsonl"
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        async for doc in db[collection].find(query).sort("_id", 1):
            handle.write(json.dumps(doc, ensure_ascii=False, default=_json_default))
            handle.write("\n")
            count += 1
    return count


async def main() -> None:
    parser = argparse.ArgumentParser()
    add_user_email_argument(parser)
    parser.add_argument("--out-dir", type=Path, default=Path("storage/backups/user_exports"))
    args = parser.parse_args()

    user_id = await resolve_user_id(args.email)
    normalized_email = args.email.strip().lower().replace("@", "_at_").replace(".", "_")
    export_dir = args.out_dir / f"{normalized_email}_{_stamp()}"
    export_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "email": args.email.strip().lower(),
        "user_id": str(user_id),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "collections": {},
    }
    for collection in COLLECTION_FILTERS:
        count = await _write_collection(export_dir, collection, user_id)
        manifest["collections"][collection] = count
        print(f"{collection}: {count}")

    (export_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Export written to: {export_dir}")
    await close_client()


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
