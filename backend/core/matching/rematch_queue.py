"""Ουρά rematch — Mongo-backed, εκτελείται από τον dedicated heavy worker.

Οι triggers (αλλαγή καταλόγου, chat tool, catalog scan) ΔΕΝ τρέχουν πλέον
rematch in-process στο web — βάζουν job στην ουρά. Ο worker
(scripts/run_rematch_worker.py, ξεχωριστό systemd service) τα εκτελεί:

- ΕΝΤΟΣ ωραρίου (rematch_window): Δευ 06:00 → Παρ 15:00
- ΠΑΡΑΛΛΗΛΑ (semaphore — όχι σειριακά)
- ΣΕ ΞΕΧΩΡΙΣΤΟ PROCESS → ξεχωριστό LLM semaphore → το UI δεν πεινάει ποτέ.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.db.mongo import get_db

COLLECTION = "rematch_queue"


async def enqueue_rematch(
    user_id: ObjectId | str,
    *,
    skus: list[str] | None = None,
    reason: str = "manual",
) -> dict[str, Any]:
    """Βάζει rematch στην ουρά — dedup: ένα pending/running ανά χρήστη.

    Αν υπάρχει ήδη pending job για τον χρήστη, ενοποιεί τα SKUs και δεν
    δημιουργεί δεύτερο (αποφυγή διπλού κόστους από πολλαπλούς triggers).
    """
    db = get_db()
    object_id = ObjectId(str(user_id))
    now = datetime.now(timezone.utc)
    existing = await db[COLLECTION].find_one({
        "user_id": object_id,
        "status": {"$in": ["pending", "running"]},
    })
    if existing:
        update: dict[str, Any] = {"$set": {"updated_at": now}}
        if skus:
            merged = sorted(set(existing.get("skus") or []) | set(skus))
            update["$set"]["skus"] = merged
        await db[COLLECTION].update_one({"_id": existing["_id"]}, update)
        return {"queued": False, "status": existing.get("status"),
                "job_id": str(existing["_id"]), "reason": "already_queued"}
    doc = {
        "user_id": object_id,
        "skus": sorted(skus) if skus else None,
        "reason": reason,
        "status": "pending",
        "created_at": now,
        "updated_at": now,
        "started_at": None,
        "finished_at": None,
        "result": None,
        "error": None,
    }
    res = await db[COLLECTION].insert_one(doc)
    logger.info("rematch queue: enqueued user={} reason={} skus={}",
                user_id, reason, skus)
    return {"queued": True, "status": "pending", "job_id": str(res.inserted_id)}


async def claim_next_rematch() -> dict[str, Any] | None:
    """Atomic claim του παλαιότερου pending job (status → running)."""
    from pymongo import ReturnDocument

    db = get_db()
    now = datetime.now(timezone.utc)
    doc = await db[COLLECTION].find_one_and_update(
        {"status": "pending"},
        {"$set": {"status": "running", "started_at": now, "updated_at": now}},
        sort=[("created_at", 1)],
        return_document=ReturnDocument.AFTER,
    )
    return doc


async def finish_rematch(
    job_id: Any,
    *,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    db = get_db()
    now = datetime.now(timezone.utc)
    await db[COLLECTION].update_one(
        {"_id": job_id},
        {"$set": {
            "status": "failed" if error else "done",
            "result": result,
            "error": error,
            "finished_at": now,
            "updated_at": now,
        }},
    )


async def queue_state_for_user(user_id: ObjectId | str) -> dict[str, Any] | None:
    """Τελευταίο job του χρήστη (για το status endpoint του UI)."""
    db = get_db()
    doc = await db[COLLECTION].find_one(
        {"user_id": ObjectId(str(user_id))},
        sort=[("created_at", -1)],
    )
    if not doc:
        return None
    return {
        "status": doc.get("status"),
        "reason": doc.get("reason"),
        "skus": doc.get("skus"),
        "created_at": doc.get("created_at"),
        "started_at": doc.get("started_at"),
        "finished_at": doc.get("finished_at"),
        "result": doc.get("result"),
        "error": doc.get("error"),
    }
