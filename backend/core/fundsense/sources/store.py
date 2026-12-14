"""FundSense store — upsert με provenance/checksum για κάθε fs_ συλλογή.

Ίδιο checksum → μόνο last_seen· αλλαγή → update + revision+1.
Κάθε doc: source/source_id/checksum/first_seen/last_seen/updated_at/revision.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.core.fundsense.sources.base import content_checksum, now_utc

COLLECTION = "fs_opportunities"
RUNS = "fs_ingest_runs"
FUNDED_PROJECTS = "fs_funded_projects"


async def upsert_documents(
    db: Any, collection: str, source: str, items: list[dict[str, Any]],
) -> dict[str, int]:
    stats = {"inserted": 0, "updated": 0, "unchanged": 0}
    for item in items:
        item = dict(item)
        item["source"] = source
        item["checksum"] = content_checksum(item)
        existing = await db[collection].find_one(
            {"source": source, "source_id": item["source_id"]},
            {"_id": 1, "checksum": 1})
        now = now_utc()
        if not existing:
            await db[collection].insert_one({
                **item, "first_seen": now, "last_seen": now,
                "updated_at": now, "revision": 1,
            })
            stats["inserted"] += 1
        elif existing.get("checksum") != item["checksum"]:
            await db[collection].update_one(
                {"_id": existing["_id"]},
                {"$set": {**item, "last_seen": now, "updated_at": now},
                 "$inc": {"revision": 1}})
            stats["updated"] += 1
        else:
            await db[collection].update_one(
                {"_id": existing["_id"]}, {"$set": {"last_seen": now}})
            stats["unchanged"] += 1
    return stats


async def upsert_opportunities(
    db: Any, source: str, items: list[dict[str, Any]],
) -> dict[str, int]:
    return await upsert_documents(db, COLLECTION, source, items)


async def record_run(
    db: Any, source: str, *,
    status: str,
    stats: dict[str, int],
    error: str | None,
    started_at: datetime,
) -> None:
    finished = datetime.now(timezone.utc)
    await db[RUNS].insert_one({
        "source": source,
        "status": status,
        "stats": stats,
        "error": error,
        "started_at": started_at,
        "finished_at": finished,
        "duration_ms": int((finished - started_at).total_seconds() * 1000),
    })
