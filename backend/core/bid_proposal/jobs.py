from __future__ import annotations

import asyncio
import socket
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.bid_proposal.service import generate_proposal
from backend.db.mongo import get_db
from backend.models.base import utcnow

COLLECTION = "bid_proposal_jobs"
_STALE_MINUTES = 30
_MAX_ATTEMPTS = 3
_STOP: asyncio.Event | None = None
_TASK: asyncio.Task | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("bid_id", 1), ("user_id", 1), ("status", 1)])
    await db[COLLECTION].create_index([("status", 1), ("created_at", 1)])
    await db[COLLECTION].create_index("claim_until")


async def enqueue(user: Any, bid_id: str,
                  org: dict[str, Any] | None = None,
                  db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    try:
        bid_oid = ObjectId(bid_id)
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid bid id") from exc
    room = await db["bid_rooms"].find_one({"_id": bid_oid, "user_id": user.id})
    if not room:
        raise LookupError("Bid room not found")
    active = await db[COLLECTION].find_one({
        "bid_id": bid_oid,
        "user_id": user.id,
        "status": {"$in": ["queued", "running"]},
    }, sort=[("created_at", -1)])
    if active:
        return {"job_id": str(active["_id"]), "status": active.get("status"), "reused": True}
    job_id = ObjectId()
    now = utcnow()
    await db[COLLECTION].insert_one({
        "_id": job_id,
        "bid_id": bid_oid,
        "user_id": user.id,
        "tenant_id": ObjectId(str(room.get("tenant_id") or user.id)),
        "status": "queued",
        "step": "queued",
        "percent": 0,
        "attempts": 0,
        "created_at": now,
        "updated_at": now,
    })
    return {"job_id": str(job_id), "status": "queued", "reused": False}


async def get_job(user: Any, bid_id: str, job_id: str,
                  db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    try:
        bid_oid = ObjectId(bid_id)
        jid = ObjectId(job_id)
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid id") from exc
    row = await db[COLLECTION].find_one(
        {"_id": jid, "bid_id": bid_oid, "user_id": user.id})
    if not row:
        raise LookupError("Proposal job not found")
    return _serialize(row)


async def cancel(user: Any, bid_id: str, job_id: str,
                 db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    try:
        bid_oid = ObjectId(bid_id)
        jid = ObjectId(job_id)
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid id") from exc
    row = await db[COLLECTION].find_one(
        {"_id": jid, "bid_id": bid_oid, "user_id": user.id})
    if not row:
        raise LookupError("Proposal job not found")
    if row.get("status") == "queued":
        await db[COLLECTION].update_one(
            {"_id": jid}, {"$set": {"status": "cancelled", "updated_at": utcnow(),
                                    "step": "cancelled"}})
    elif row.get("status") == "running":
        await db[COLLECTION].update_one(
            {"_id": jid}, {"$set": {"cancel_requested": True, "updated_at": utcnow()}})
    return await get_job(user, bid_id, job_id, db=db)


def _serialize(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "job_id": str(row.get("_id")),
        "bid_id": str(row.get("bid_id")),
        "status": row.get("status"),
        "step": row.get("step"),
        "percent": int(row.get("percent") or 0),
        "error": row.get("error") or "",
        "sections": row.get("sections") or 0,
        "attempts": int(row.get("attempts") or 0),
        "created_at": row.get("created_at").isoformat() if row.get("created_at") else None,
        "updated_at": row.get("updated_at").isoformat() if row.get("updated_at") else None,
        "completed_at": row.get("completed_at").isoformat() if row.get("completed_at") else None,
    }


async def _set(job_id: ObjectId, **fields: Any) -> None:
    fields["updated_at"] = utcnow()
    try:
        await get_db()[COLLECTION].update_one({"_id": job_id}, {"$set": fields})
    except Exception:  # noqa: BLE001
        pass


async def _claim(worker: str) -> dict[str, Any] | None:
    db = get_db()
    now = _now()
    for _ in range(3):
        row = await db[COLLECTION].find_one_and_update(
            {
                "status": "queued",
                "attempts": {"$lt": _MAX_ATTEMPTS},
                "$or": [{"claim_until": {"$exists": False}},
                        {"claim_until": None},
                        {"claim_until": {"$lte": now}}],
            },
            {"$set": {
                "status": "running", "claim_owner": worker,
                "claim_until": now + timedelta(minutes=45),
                "started_at": now, "updated_at": now,
                "step": "starting", "percent": 5,
            }, "$inc": {"attempts": 1}},
            sort=[("created_at", 1)],
            return_document=True,
        )
        if row:
            return row
    return None


async def _run_job(row: dict[str, Any]) -> None:
    job_id = row["_id"]
    db = get_db()
    try:
        current = await db[COLLECTION].find_one({"_id": job_id})
        if not current or current.get("status") == "cancelled" or current.get("cancel_requested"):
            await _set(job_id, status="cancelled", step="cancelled")
            return
        await _set(job_id, step="collecting_context", percent=15)
        user = SimpleNamespace(id=row["user_id"])
        await _set(job_id, step="writing_with_llm", percent=35)
        result = await generate_proposal(user, str(row["bid_id"]), org=None)
        current = await db[COLLECTION].find_one({"_id": job_id})
        if current and current.get("cancel_requested"):
            await _set(job_id, status="cancelled", step="cancelled")
            return
        await _set(job_id, status="completed", step="completed", percent=100,
                   sections=int(result.get("total") or 0), completed_at=utcnow())
    except Exception as exc:  # noqa: BLE001
        logger.exception("bid proposal job failed {}: {}", job_id, exc)
        await _set(job_id, status="failed", step="failed",
                   error=str(exc)[:1000], completed_at=utcnow())


async def _worker_loop(stop: asyncio.Event) -> None:
    worker = f"{socket.gethostname()}:{uuid.uuid4().hex[:8]}"
    db = get_db()
    last_heartbeat = 0.0
    cutoff = _now() - timedelta(minutes=_STALE_MINUTES)
    try:
        await db[COLLECTION].update_many(
            {"status": "running", "updated_at": {"$lt": cutoff}},
            {"$set": {"status": "queued", "claim_until": None,
                      "updated_at": utcnow(), "step": "recovered"}})
    except Exception as exc:  # noqa: BLE001
        logger.warning("proposal job recovery failed: {}", exc)
    while not stop.is_set():
        now_mono = asyncio.get_running_loop().time()
        if now_mono - last_heartbeat > 30:
            try:
                await db["service_heartbeats"].update_one(
                    {"_id": "bid_proposal_worker"},
                    {"$set": {"last_seen": utcnow(), "worker": worker}},
                    upsert=True,
                )
                last_heartbeat = now_mono
            except Exception:  # noqa: BLE001
                pass
        try:
            row = await _claim(worker)
            if row:
                await _run_job(row)
                continue
        except Exception as exc:  # noqa: BLE001
            logger.warning("proposal worker loop error: {}", exc)
        try:
            await asyncio.wait_for(stop.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            continue


async def start_worker() -> None:
    global _STOP, _TASK
    if _TASK and not _TASK.done():
        return
    await ensure_indexes()
    _STOP = asyncio.Event()
    _TASK = asyncio.create_task(_worker_loop(_STOP))


async def stop_worker() -> None:
    global _STOP, _TASK
    if _STOP:
        _STOP.set()
    if _TASK:
        _TASK.cancel()
        try:
            await _TASK
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    _TASK = None
    _STOP = None
