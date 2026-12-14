"""Ζωντανή πρόοδος της αλυσίδας Bid/No-Bid — το UI δείχνει 10→99%.

ΓΙΑΤΙ: η πλήρης αλυσίδα (analyzer → compliance → pricing → draft → bid)
κρατά 1-3 λεπτά. Χωρίς progress ο χρήστης νομίζει ότι κόλλησε.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db

COLLECTION = "agent_progress"
_STALE_MINUTES = 10


def _key(tender_id: Any, user_id: Any) -> str:
    return f"bid:{tender_id}:{user_id}"


async def set_bid_progress(
    tender_id: Any, user_id: Any, *, step: str, percent: int,
) -> None:
    now = datetime.now(timezone.utc)
    try:
        await get_db()[COLLECTION].update_one(
            {"_id": _key(tender_id, user_id)},
            {"$set": {
                "tender_id": ObjectId(str(tender_id)),
                "user_id": ObjectId(str(user_id)),
                "step": step,
                "percent": max(0, min(100, int(percent))),
                "updated_at": now,
            }},
            upsert=True,
        )
    except Exception:  # noqa: BLE001 — το progress δεν σπάει ποτέ τη ροή
        pass


async def finish_bid_progress(tender_id: Any, user_id: Any, *, step: str) -> None:
    await set_bid_progress(tender_id, user_id, step=step, percent=100)


async def get_bid_progress(tender_id: Any, user_id: Any) -> dict[str, Any] | None:
    try:
        doc = await get_db()[COLLECTION].find_one(
            {"_id": _key(tender_id, user_id)})
    except Exception:  # noqa: BLE001
        return None
    if not doc:
        return None
    updated = doc.get("updated_at")
    if isinstance(updated, datetime):
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - updated > timedelta(minutes=_STALE_MINUTES):
            return None
    return {
        "step": doc.get("step"),
        "percent": doc.get("percent", 0),
        "updated_at": updated.isoformat() if isinstance(updated, datetime) else None,
    }
