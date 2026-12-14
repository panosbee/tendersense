"""Ασύγχρονη ουρά matching — το crawl ΔΕΝ κάνει πλέον inline matching.

Πριν: κάθε authority που κατέβαζε 80 tenders έκανε Chroma+rerank+AI gate
inline (~115s/authority) → ο κύκλος των 39 δεν ολοκληρωνόταν ποτέ.

Τώρα: το crawl κάνει μόνο listing+upsert και γράφει τα changed tenders εδώ.
Ένα scheduler job (match_drain) τα κάνει matching σε batches, ανεξάρτητα
από τους crawlers.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, Awaitable

from bson import ObjectId
from loguru import logger
from pymongo import UpdateOne

from backend.core.jobs.claims import (
    claim_batch, claim_heartbeat, complete_claims, quarantine_claims,
    release_claims,
)
from backend.core.jobs.leases import make_owner
from backend.config import get_settings

COLLECTION = "pending_match_tenders"
MAX_BATCH = 80
MATCH_CONCURRENCY = 4


async def enqueue_tenders(db: Any, tender_ids: list[ObjectId]) -> int:
    """Idempotent upsert τnν changed tenders για μελλοντικό matching."""
    ids = [tid for tid in (tender_ids or []) if tid is not None]
    if not ids:
        return 0
    now = datetime.now(timezone.utc)
    ops = [
        UpdateOne(
            {"tender_id": tid},
            {"$setOnInsert": {"tender_id": tid, "added_at": now,
                              "attempts": 0}},
            upsert=True,
        )
        for tid in ids
    ]
    try:
        res = await db[COLLECTION].bulk_write(ops, ordered=False)
        return int(res.upserted_count or 0)
    except Exception as exc:  # noqa: BLE001
        logger.warning("pending match enqueue failed: {}", exc)
        return 0


async def _quarantine_exhausted(db: Any, max_attempts: int) -> int:
    now = datetime.now(timezone.utc)
    query = {
        "claim_attempts": {"$gte": max_attempts},
        "$or": [
            {"claim_until": {"$exists": False}},
            {"claim_until": None},
            {"claim_until": {"$lte": now}},
        ],
    }
    rows = [row async for row in db[COLLECTION].find(query).limit(500)]
    ids = [row["_id"] for row in rows]
    if not ids:
        return 0
    try:
        quarantine = db["queue_quarantine"]
    except (KeyError, TypeError):
        return 0
    moved = await quarantine_claims(
        db[COLLECTION], quarantine, ids,
        make_owner("pending_match_exhausted"), queue=COLLECTION,
        reason="max_claim_attempts", max_attempts=max_attempts)
    if moved:
        logger.warning("pending match: quarantined {} exhausted rows", moved)
    return moved


async def _drain_pending_matches(
    db: Any,
    match_fn: Callable[..., Awaitable[dict[str, Any]]],
    *,
    batch: int = MAX_BATCH,
    owner: str | None = None,
) -> dict[str, int]:
    """Claim, match, then complete per-row queue items."""
    limit = max(1, int(batch))
    await _quarantine_exhausted(
        db, max(1, int(getattr(
            get_settings(), "pending_match_claim_max_attempts", 3))))
    owner = owner or make_owner("pending_match")
    half = max(1, limit // 2)
    old = await claim_batch(
        db[COLLECTION], {}, owner=owner, limit=limit - half,
        ttl_sec=60, sort=[("added_at", 1)])
    fresh = await claim_batch(
        db[COLLECTION], {"_id": {"$nin": [r["_id"] for r in old]}},
        owner=owner, limit=half, ttl_sec=60, sort=[("added_at", -1)])
    rows = [*old, *fresh][:limit]
    if not rows:
        return {"drained": 0, "matched": 0}
    queue_ids = [r["_id"] for r in rows]
    ids = [r["tender_id"] for r in rows]
    from backend.models.tender import Tender

    docs = await db["tenders"].find({"_id": {"$in": ids}}).to_list(len(ids))
    tenders: list[Tender] = []
    found: set[ObjectId] = set()
    for doc in docs:
        try:
            t = Tender.model_validate(doc)
            t.id = doc.get("_id")
            tenders.append(t)
            found.add(doc.get("_id"))
        except Exception as exc:  # noqa: BLE001 — μη σκάσει το drain
            logger.warning("pending match: invalid tender {}: {}",
                           doc.get("_id"), exc)
            found.add(doc.get("_id"))
    matched = 0
    if tenders:
        try:
            # Accuracy-preserving throughput: every tender still goes through
            # the full matcher/LLM gate, but independent tenders run in
            # parallel groups instead of one giant sequential call.
            per_group = max(1, (len(tenders) + MATCH_CONCURRENCY - 1)
                            // MATCH_CONCURRENCY)
            groups = [tenders[i:i + per_group]
                      for i in range(0, len(tenders), per_group)]
            hb_stop = asyncio.Event()
            hb_task = asyncio.create_task(claim_heartbeat(
                db[COLLECTION], queue_ids, owner, ttl_sec=60,
                stop=hb_stop))
            try:
                timeout = max(60, int(getattr(
                    get_settings(), "pending_match_timeout_sec", 600)))
                results = await asyncio.wait_for(
                    asyncio.gather(
                        *(match_fn(group, enrich_thin=False) for group in groups),
                        return_exceptions=True,
                    ),
                    timeout=timeout,
                )
            finally:
                hb_stop.set()
                await hb_task
            for result in results:
                if isinstance(result, BaseException):
                    raise result
                matched += int((result or {}).get("matches_persisted") or 0)
        except Exception as exc:  # noqa: BLE001
            logger.exception("pending match drain failed: {}", exc)
            await quarantine_claims(
                db[COLLECTION], db["queue_quarantine"], queue_ids, owner,
                queue=COLLECTION, reason=str(exc), max_attempts=3)
            await release_claims(db[COLLECTION], queue_ids, owner)
            return {"drained": 0, "matched": 0}
    await complete_claims(db[COLLECTION], queue_ids, owner)
    return {"drained": len(ids), "matched": matched}


async def drain_pending_matches(
    db: Any,
    match_fn: Callable[..., Awaitable[dict[str, Any]]],
    *,
    batch: int = MAX_BATCH,
    lease_key: str | None = None,
) -> dict[str, int]:
    """Per-row claim wrapper; multiple workers may drain concurrently.

    ``lease_key`` is kept for call-site compatibility and no longer serializes
    the whole queue. Atomic per-row claims prevent duplicate processing.
    """
    owner = make_owner("pending_match")
    return await _drain_pending_matches(
        db, match_fn, batch=batch, owner=owner)
