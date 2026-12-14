"""Bounded index/match queue για tenders — progressive sweeps χωρίς 30λεπτα.

Πρόβλημα: κάθε window crawl (diavgeia/kimdis/eshdis/notices) έκανε
index+match σε ΟΛΑ τα changed tenders με τη μία → 30' timeouts όταν το
backlog ήταν μεγάλο, και η ουρά των heavy jobs βούλωνε με διπλότυπα.

Λύση: τα changed tenders μπαίνουν σε ουρά (dedup ανά source+source_id) και
κάθε run επεξεργάζεται έως `budget` — τα υπόλοιπα προχωρούν στα επόμενα
runs. Καμία δουλειά δεν χάνεται· τίποτα δεν ξανακατεβαίνει.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from loguru import logger

from backend.config import get_settings
from backend.core.jobs.claims import (
    claim_batch, claim_heartbeat, complete_claims, quarantine_claims,
    release_claims,
)
from backend.core.jobs.leases import make_owner
from backend.db.mongo import get_db
from backend.models.tender import Tender

COLLECTION = "crawler_pending_tenders"
OVERFLOW_COLLECTION = "crawler_pending_overflow"


async def enqueue_tenders(tenders: Iterable[Tender], *, op: str = "match") -> int:
    """Dedup upsert στην ουρά — επαναλαμβανόμενα sweeps δεν διπλασιάζουν."""
    db = get_db()
    now = datetime.now(timezone.utc)
    cap = max(100, int(getattr(
        get_settings(), "crawler_pending_cap", 2000)))
    hot = await db[COLLECTION].count_documents({})
    try:
        overflow = db[OVERFLOW_COLLECTION]
    except (KeyError, TypeError):
        overflow = db[COLLECTION]
    queued = 0
    for t in tenders:
        sid = getattr(t, "source_id", None)
        src = getattr(t, "source", None)
        if not sid or not src:
            continue
        insert_fields: dict[str, Any] = {
            "source": src, "source_id": sid, "added_at": now,
        }
        # Mongo rejects the same path in both $set and $setOnInsert. For
        # match we set `op` via $set (upgrades an existing index row); for
        # index we set it only on insert. Never downgrade match -> index.
        if op != "match":
            insert_fields["op"] = op
        update: dict[str, Any] = {"$setOnInsert": insert_fields}
        if op == "match":
            update["$set"] = {"op": "match", "updated_at": now}
        target = db[COLLECTION] if hot < cap else overflow
        res = await target.update_one(
            {"source": src, "source_id": sid},
            update,
            upsert=True,
        )
        if res.upserted_id is not None:
            queued += 1
            if target is db[COLLECTION]:
                hot += 1
    return queued


async def pending_count() -> int:
    return await get_db()[COLLECTION].count_documents({})


def _to_tender(doc: dict[str, Any]) -> Tender:
    data = dict(doc)
    if "_id" in data:
        data["id"] = data.pop("_id")
    return Tender(**data)


async def _select_work(db: Any, query: dict[str, Any], limit: int,
                       owner: str | None = None) -> list[dict[str, Any]]:
    """Take half newest + half oldest so fresh tenders are not stuck behind a backlog.

    With ``owner`` this claims rows atomically; the old selection path remains
    for direct/test callers.
    """
    if limit <= 0:
        return []
    if owner:
        ratio = min(0.9, max(0.1, float(getattr(
            get_settings(), "crawler_fresh_ratio", 0.6))))
        fresh_limit = max(1, min(limit - 1, int(round(limit * ratio))))
        old_limit = max(1, limit - fresh_limit)
        old = await claim_batch(
            db[COLLECTION], query, owner=owner, limit=old_limit,
            ttl_sec=60, sort=[("added_at", 1)])
        fresh = await claim_batch(
            db[COLLECTION],
            {**query, "_id": {"$nin": [r["_id"] for r in old]}},
            owner=owner, limit=fresh_limit, ttl_sec=60,
            sort=[("added_at", -1)])
        return [*old, *fresh][:limit]
    total = await db[COLLECTION].count_documents(query)
    if total <= max(100, limit * 2):
        return [row async for row in db[COLLECTION].find(query).sort("added_at", 1).limit(limit)]
    half = max(1, limit // 2)
    fresh = [row async for row in db[COLLECTION].find(query).sort("added_at", -1).limit(half)]
    old = [row async for row in db[COLLECTION].find(query).sort("added_at", 1).limit(limit - half)]
    merged: dict[Any, dict[str, Any]] = {}
    # Process the oldest backlog first; otherwise the oldest 125 items wait
    # behind every fresh batch forever and the queue age never improves.
    for row in [*old, *fresh]:
        merged[row.get("_id")] = row
    return list(merged.values())[:limit]


async def _promote_overflow(db: Any) -> int:
    try:
        overflow = db[OVERFLOW_COLLECTION]
        hot_coll = db[COLLECTION]
    except (KeyError, TypeError):
        return 0
    cap = max(100, int(getattr(
        get_settings(), "crawler_pending_cap", 2000)))
    hot = await hot_coll.count_documents({})
    slots = max(0, cap - hot)
    if not slots:
        return 0
    rows = [row async for row in overflow.find({}).sort("added_at", 1).limit(slots)]
    moved = 0
    for row in rows:
        payload = {k: v for k, v in row.items() if k != "_id"}
        await hot_coll.update_one(
            {"source": row.get("source"), "source_id": row.get("source_id")},
            {"$set": payload}, upsert=True)
        await overflow.delete_one({"_id": row["_id"]})
        moved += 1
    if moved:
        logger.info("crawler pending: promoted {} overflow rows", moved)
    return moved


async def _quarantine_exhausted(db: Any, max_attempts: int) -> int:
    """Remove permanently failing rows from the hot queue after N tries."""
    now = datetime.now(timezone.utc)
    query = {
        "claim_attempts": {"$gte": max_attempts},
        "$or": [
            {"claim_until": {"$exists": False}},
            {"claim_until": None},
            {"claim_until": {"$lte": now}},
        ],
    }
    rows = [row async for row in db[COLLECTION].find(query).limit(1000)]
    ids = [row["_id"] for row in rows]
    if not ids:
        return 0
    try:
        quarantine = db["queue_quarantine"]
    except (KeyError, TypeError):
        return 0
    moved = await quarantine_claims(
        db[COLLECTION], quarantine, ids,
        make_owner("crawler_pending_exhausted"), queue=COLLECTION,
        reason="max_claim_attempts", max_attempts=max_attempts)
    if moved:
        logger.warning("crawler pending: quarantined {} exhausted rows", moved)
    return moved


async def _drain_pending(
    budget: int | None = None, *, deadline_sec: float | None = None,
    owner: str | None = None, lane: str | None = None,
) -> dict[str, int]:
    """ΔΥΟ ΦΑΣΕΙΣ (FIFO ανά φάση — ΠΟΤΕ τα φθηνά πίσω από τα ακριβά!):

    1) **op=index** — embeddings ΜΟΝΟ (χωρίς LLM), μεγάλο budget
       (``crawler_index_budget_per_run``)· ΔΕΝ μπλοκάρεται πίσω από τα LLM
       matches (πραγματικό περιστατικό: 5.341 kimdis index items κολλημένα
       πίσω από 300 ακριβά matches → backlog >5.000 → degraded alert!).
    2) **op=match** — LLM gate, budget-aware με ``deadline_sec`` ως είχε.

    Τα επεξεργασμένα διαγράφονται, τα αποτυχημένα μένουν για retry."""
    from backend.core.embeddings.tender_indexer import index_tenders
    from backend.core.matching.service import match_tenders

    settings = get_settings()
    mlimit = budget if budget is not None else settings.crawler_match_budget_per_run
    db = get_db()
    await _promote_overflow(db)
    await _quarantine_exhausted(
        db, max(1, int(getattr(settings, "crawler_claim_max_attempts", 3))))
    lane_query: dict[str, Any] = {}
    if lane in ("fresh", "backfill"):
        minutes = max(1, int(getattr(
            settings, "crawler_fresh_window_minutes", 60)))
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        lane_query = ({"added_at": {"$gte": cutoff}} if lane == "fresh"
                      else {"added_at": {"$lt": cutoff}})
    started = time.monotonic()
    state = {"indexed": 0, "matched": 0}

    async def _run(items: list[dict[str, Any]], *,
                   do_match: bool, slice_size: int,
                   owner: str | None = None) -> int:
        processed_ids: list[Any] = []
        for start in range(0, len(items), slice_size):
            if (processed_ids and deadline_sec is not None
                    and time.monotonic() - started >= deadline_sec):
                break
            chunk = items[start:start + slice_size]
            chunk_ids = [i["_id"] for i in chunk]
            pairs = [(i["source"], i["source_id"]) for i in chunk]
            docs: dict[tuple[str, str], dict[str, Any]] = {}
            query = {"$or": [{"source": s, "source_id": sid} for s, sid in pairs]}
            async for doc in db["tenders"].find(query):
                docs[(doc.get("source"), doc.get("source_id"))] = doc
            tenders = [_to_tender(docs[p]) for p in pairs if p in docs]
            timed_out = False
            try:
                # ⚠️ SYNC CPU (E5 embeddings!) → ΣΕ THREAD — αλλιώς κλειδώνει το loop!
                # (Με 6ήμερο incident 12/10: sync index_tenders σε batch
                #  κράτησε το event loop → hang → SIGKILL!)
                # + HARD TIMEOUT: αν το to_thread δεν επιστρέψει, δεν περιμένουμε
                # για πάντα, το timeout το job συνεχίζει με το επόμενο (backlog
                # ήταν 5.4k, drain κόλλαγε 10'+ χωρίς progress 18/10!).
                if tenders:
                    try:
                        state["indexed"] += await asyncio.wait_for(
                            asyncio.to_thread(index_tenders, tenders),
                            timeout=max(60, int(getattr(
                                settings, "crawler_index_timeout_sec", 600))))
                    except asyncio.TimeoutError:
                        timed_out = True
                        logger.warning(
                            "pending drain: index timeout ({} docs) → "
                            "παραμένουν στην ουρά", len(tenders))
                if do_match and tenders and not timed_out:
                    try:
                        # Batch independent tenders into full matcher calls.
                        # One call per tender re-loads catalog profiles and the
                        # AI gate for every row; grouping preserves the full
                        # gate/accuracy while cutting the per-tender overhead.
                        group_size = max(1, int(getattr(
                            settings, "crawler_match_group_size", 20)))
                        concurrency = max(1, int(getattr(
                            settings, "crawler_match_concurrency", 8)))
                        groups = [
                            tenders[i:i + group_size]
                            for i in range(0, len(tenders), group_size)
                        ]
                        sem = asyncio.Semaphore(concurrency)

                        match_timeout = max(
                            60, int(getattr(
                                settings, "crawler_match_timeout_sec", 600)))

                        async def _match_group(
                            group: list[Tender],
                        ) -> dict[str, Any]:
                            async with sem:
                                return await asyncio.wait_for(
                                    match_tenders(group),
                                    timeout=match_timeout)

                        results = await asyncio.gather(
                            *(_match_group(group) for group in groups),
                            return_exceptions=True,
                        )

                        errors = [
                            r for r in results
                            if isinstance(r, BaseException)
                        ]
                        if errors:
                            raise errors[0]
                        state["matched"] += sum(
                            int((stats or {}).get("matches_persisted", 0))
                            for stats in results
                        )
                    except asyncio.TimeoutError:
                        timed_out = True
                        logger.warning("pending drain: match timeout → "
                                       "παραμένουν στην ουρά")
            except Exception as exc:  # noqa: BLE001 — δεν πετάμε το job, θα retry
                logger.exception(
                    "crawler pending drain failed — τα items μένουν στην ουρά: {}",
                    exc)
                if owner:
                    await quarantine_claims(
                        db[COLLECTION], db["queue_quarantine"],
                        chunk_ids, owner,
                        queue=COLLECTION, reason=str(exc), max_attempts=3)
                    await release_claims(db[COLLECTION], chunk_ids, owner)
                elif processed_ids:
                    await db[COLLECTION].delete_many(
                        {"_id": {"$in": list(processed_ids)}})
                return len(processed_ids)
            if timed_out:
                # ΠΟΤΕ μη σβήσεις chunk που δεν ολοκληρώθηκε: χάνουμε matches
                # και η ουρά φαίνεται «καθαρή» ενώ η δουλειά δεν έγινε.
                if owner:
                    await quarantine_claims(
                        db[COLLECTION], db["queue_quarantine"],
                        chunk_ids, owner,
                        queue=COLLECTION, reason="timeout", max_attempts=3)
                    await release_claims(db[COLLECTION], chunk_ids, owner)
                break
            if owner:
                await complete_claims(
                    db[COLLECTION], [i["_id"] for i in chunk], owner)
            processed_ids.extend(i["_id"] for i in chunk)
        if processed_ids and not owner:
            await db[COLLECTION].delete_many(
                {"_id": {"$in": list(processed_ids)}})
        return len(processed_ids)

    async def _run_phase(items: list[dict[str, Any]], *, do_match: bool,
                         slice_size: int) -> int:
        if not owner or not items:
            return await _run(items, do_match=do_match, slice_size=slice_size,
                              owner=owner)
        stop = asyncio.Event()
        hb = asyncio.create_task(claim_heartbeat(
            db[COLLECTION], [i["_id"] for i in items], owner,
            ttl_sec=60, stop=stop))
        try:
            return await _run(items, do_match=do_match,
                              slice_size=slice_size, owner=owner)
        finally:
            stop.set()
            await hb
            await release_claims(
                db[COLLECTION], [i["_id"] for i in items], owner)

    # Φάση 1: index-only — γρήγορη (embeddings), ΠΟΤΕ πίσω από τα LLM matches.
    idx_limit = max(0, int(getattr(settings, "crawler_index_budget_per_run", 600)))
    processed = 0
    idx_items: list[dict[str, Any]] = []
    idx_prefix: list[dict[str, Any]] = []
    if idx_limit:
        idx_items = await _select_work(
            db, {"op": "index", **lane_query}, idx_limit, owner=owner)
        if idx_items:
            idx_prefix = idx_items[:min(100, len(idx_items))]
            processed += await _run_phase(
                idx_prefix, do_match=False, slice_size=25)

    # Φάση 2: match — LLM gate με budget/deadline ως σήμερα.
    match_items = await _select_work(
        db, {"op": "match", **lane_query}, mlimit, owner=owner)
    if match_items:
        # Μικρότερα slices: ένα timeout σε 5 tenders δεν πρέπει να ακυρώνει
        # ολόκληρο το chunk (το matcher κάνει LLM gate για κάθε product).
        _wave = max(1, int(getattr(settings, "crawler_match_wave_size", 40)))
        processed += await _run_phase(
            match_items, do_match=True, slice_size=_wave)

    idx_rest = idx_items[len(idx_prefix):]
    if idx_rest:
        processed += await _run_phase(
            idx_rest, do_match=False, slice_size=25)

    remaining = await pending_count()
    logger.info(
        "crawler pending drain: processed={} indexed={} matched={} remaining={}",
        processed, state["indexed"], state["matched"], remaining,
    )
    return {
        "processed": processed,
        "indexed": state["indexed"],
        "matches_persisted": state["matched"],
        "remaining": remaining,
    }

async def drain_pending(
    budget: int | None = None, *, deadline_sec: float | None = None,
    lease_key: str | None = None, lane: str | None = None,
) -> dict[str, int]:
    """Per-row claim wrapper; multiple workers may drain different rows.

    The old global queue lease is intentionally not acquired here. ``lease_key``
    is retained for call-site compatibility and to keep explicit claim mode.
    """
    if not lease_key:
        return await _drain_pending(
            budget, deadline_sec=deadline_sec, lane=lane)

    from backend.core.jobs.leases import make_owner

    return await _drain_pending(
        budget, deadline_sec=deadline_sec,
        owner=make_owner("crawler_pending"), lane=lane)
