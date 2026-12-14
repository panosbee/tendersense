"""One-time migration: pending_match_tenders -> canonical crawler queue."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from backend.db.mongo import get_db


async def migrate(db: Any) -> dict[str, int]:
    rows = await db["pending_match_tenders"].find({}).to_list(None)
    moved = skipped = 0
    for row in rows:
        tender_id = row.get("tender_id")
        tender = await db["tenders"].find_one(
            {"_id": tender_id}, {"source": 1, "source_id": 1})
        if not tender or not tender.get("source") or not tender.get("source_id"):
            skipped += 1
            await db["pending_match_tenders"].delete_one({"_id": row["_id"]})
            continue
        now = datetime.now(timezone.utc)
        await db["crawler_pending_tenders"].update_one(
            {"source": tender["source"], "source_id": tender["source_id"]},
            {"$set": {"op": "match", "updated_at": now},
             "$setOnInsert": {
                 "source": tender["source"],
                 "source_id": tender["source_id"],
                 "added_at": row.get("added_at") or now,
             }},
            upsert=True,
        )
        await db["pending_match_tenders"].delete_one({"_id": row["_id"]})
        moved += 1
    return {"moved": moved, "skipped": skipped}


async def main() -> None:
    result = await migrate(get_db())
    print(result)


if __name__ == "__main__":
    asyncio.run(main())
