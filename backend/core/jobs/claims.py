"""Atomic per-row queue claims, independent of process-local schedulers.

A worker claims rows with a short lease and an owner id. The source row remains
the source of truth; a crash expires the claim instead of losing work. This is
the bridge from global drain leases to durable per-row ownership.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo import ReturnDocument
from loguru import logger


async def claim_batch(
    collection: Any, query: dict[str, Any] | None, *,
    owner: str, limit: int = 50, ttl_sec: int = 900,
    sort: list[tuple[str, int]] | None = None,
) -> list[dict[str, Any]]:
    """Claim up to ``limit`` currently-unclaimed/expired rows atomically."""
    if limit <= 0:
        return []
    now = datetime.now(timezone.utc)
    q = {
        "$and": [
            query or {},
            {"$or": [
                {"claim_until": {"$exists": False}},
                {"claim_until": None},
                {"claim_until": {"$lte": now}},
            ]},
        ]
    }
    out: list[dict[str, Any]] = []
    for _ in range(max(1, limit)):
        try:
            doc = await collection.find_one_and_update(
                q,
                {"$set": {"claim_owner": owner,
                          "claim_until": now + timedelta(seconds=max(15, ttl_sec)),
                          "claimed_at": now},
                 "$inc": {"claim_attempts": 1}},
                sort=sort or [("added_at", 1)],
                return_document=ReturnDocument.AFTER,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("claim_batch failed: {}", exc)
            break
        if doc is None:
            break
        out.append(doc)
    return out


async def complete_claims(collection: Any, ids: list[Any], owner: str) -> int:
    if not ids:
        return 0
    try:
        res = await collection.delete_many(
            {"_id": {"$in": ids}, "claim_owner": owner})
        return int(res.deleted_count or 0)
    except Exception as exc:  # noqa: BLE001
        logger.warning("complete_claims failed: {}", exc)
        return 0


async def release_claims(collection: Any, ids: list[Any], owner: str) -> int:
    """Make claims immediately available to another worker (attempts retained)."""
    if not ids:
        return 0
    try:
        res = await collection.update_many(
            {"_id": {"$in": ids}, "claim_owner": owner},
            {"$unset": {"claim_owner": "", "claim_until": "", "claimed_at": ""}},
        )
        return int(res.modified_count or 0)
    except Exception as exc:  # noqa: BLE001
        logger.warning("release_claims failed: {}", exc)
        return 0


async def renew_claims(collection: Any, ids: list[Any], owner: str,
                       ttl_sec: int = 900) -> int:
    if not ids:
        return 0
    try:
        res = await collection.update_many(
            {"_id": {"$in": ids}, "claim_owner": owner},
            {"$set": {"claim_until": datetime.now(timezone.utc)
                      + timedelta(seconds=max(15, ttl_sec))}},
        )
        return int(res.modified_count or 0)
    except Exception as exc:  # noqa: BLE001
        logger.warning("renew_claims failed: {}", exc)
        return 0


async def claim_heartbeat(
    collection: Any, ids: list[Any], owner: str, *,
    ttl_sec: int = 900, stop: asyncio.Event,
) -> None:
    """Renew a claim set until stop is set (for long batches)."""
    interval = max(5.0, ttl_sec / 3.0)
    while not stop.is_set():
        await renew_claims(collection, ids, owner, ttl_sec=ttl_sec)
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


async def quarantine_claims(
    collection: Any, quarantine_collection: Any, ids: list[Any],
    owner: str, *, queue: str, reason: str = "",
    max_attempts: int = 3,
) -> int:
    """Move exhausted claims out of a queue without losing their payload."""
    if not ids:
        return 0
    try:
        docs = await collection.find(
            {"_id": {"$in": ids},
             "claim_attempts": {"$gte": max_attempts}}).to_list(len(ids))
    except Exception as exc:  # noqa: BLE001
        logger.warning("quarantine read failed: {}", exc)
        return 0
    moved = 0
    now = datetime.now(timezone.utc)
    for d in docs:
        qid = f"{queue}:{d.get('_id')}"
        try:
            await quarantine_collection.update_one(
                {"_id": qid},
                {"$setOnInsert": {
                    "queue": queue, "source_id": d.get("_id"),
                    "doc": d, "attempts": d.get("claim_attempts"),
                    "reason": reason[:500], "created_at": now,
                }},
                upsert=True,
            )
            await collection.delete_one({"_id": d["_id"]})
            moved += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("quarantine move failed {}: {}", qid, exc)
    return moved
