"""Engagement telemetry — implicit signals, χωρίς κόπο χρήστη.

Καταγράφουμε ό,τι κάνει ο χρήστης (status, draft, bid room) ώστε να έχουμε
calibration σήμα ακόμα κι όταν δεν πατάει feedback. Ποτέ δεν σπάει τη ροή:
κάθε αποτυχία καταγράφεται σε debug και συνεχίζουμε.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.db.mongo import get_db

COLLECTION = "engagement_events"


async def record(
    user_id: Any,
    kind: str,
    *,
    source: str | None = None,
    source_id: str | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    try:
        await get_db()[COLLECTION].insert_one({
            "user_id": user_id,
            "kind": kind,
            "source": source,
            "source_id": source_id,
            "meta": meta or {},
            "created_at": datetime.now(timezone.utc),
        })
    except Exception as exc:  # noqa: BLE001 — το telemetry δεν σπάει ροές
        logger.debug("engagement record failed ({}): {}", kind, exc)


async def counts_for_user(db: Any, user_id: Any, *, days: int = 90) -> dict[str, int]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out: dict[str, int] = {}
    async for row in db[COLLECTION].aggregate([
        {"$match": {"user_id": user_id, "created_at": {"$gte": since}}},
        {"$group": {"_id": "$kind", "n": {"$sum": 1}}},
    ]):
        out[str(row.get("_id"))] = int(row.get("n") or 0)
    return out
