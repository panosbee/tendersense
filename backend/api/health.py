"""Health endpoints — DB ping, pipeline heartbeat, version info."""  # noqa: D205
from __future__ import annotations

import time

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends

from backend import __version__
from backend.db.mongo import ping
from backend.deps import require_admin

router = APIRouter(prefix="/api/health", tags=["health"])

# ── In-memory heartbeat tracking (written by scheduler jobs) ────────────────

_STARTED_AT = datetime.now(timezone.utc)
_HEARTBEATS: dict[str, dict[str, Any]] = {}
_LAST_MATCH_CYCLE: dict[str, Any] = {}


def record_job_ok(label: str, *, max_interval_minutes: int = 30) -> None:
    """Called by scheduler after a successful job run."""
    entry = _HEARTBEATS.get(label, {})
    entry.update(
        label=label,
        last_ok_at_iso=datetime.now(timezone.utc).isoformat(),
        consecutive_failures=0,
        total_runs=entry.get("total_runs", 0) + 1,
        max_interval_minutes=max_interval_minutes,
        healthy=True,
    )
    _HEARTBEATS[label] = entry


def record_job_failure(label: str, error: str, *, max_interval_minutes: int = 30) -> None:
    """Called by scheduler after a failed job run."""
    entry = _HEARTBEATS.get(label, {})
    failures = entry.get("consecutive_failures", 0) + 1
    entry.update(
        label=label,
        last_error=error,
        last_error_at_iso=datetime.now(timezone.utc).isoformat(),
        consecutive_failures=failures,
        total_runs=entry.get("total_runs", 0) + 1,
        total_failures=entry.get("total_failures", 0) + 1,
        max_interval_minutes=max_interval_minutes,
        # ΜΕΤΑ την αύξηση (πριν: μετά την 3η αποτυχία έδειχνε healthy=True)
        healthy=failures < 3,
    )
    _HEARTBEATS[label] = entry


def record_match_cycle(stats: dict[str, Any]) -> None:
    """Called by the matching service after each cycle."""
    _LAST_MATCH_CYCLE.clear()
    _LAST_MATCH_CYCLE.update(stats)
    _LAST_MATCH_CYCLE["recorded_at_iso"] = datetime.now(timezone.utc).isoformat()


# ── Routes ──────────────────────────────────────────────────────────────────

@router.get("")
async def health() -> dict[str, Any]:
    """Quick health check for external uptime monitors (UptimeRobot etc.).

    Returns 200 + ``status=ok`` if Mongo is reachable, Qdrant has vectors
    and no job has critically failed OR gone stale. External monitors should
    alert on ``status=degraded``.
    """
    mongo_ok = False
    mongo_ms = 0
    try:
        t0 = time.perf_counter()
        await ping()
        mongo_ms = round((time.perf_counter() - t0) * 1000)
        mongo_ok = True
    except Exception:
        pass

    # Staleness: job που δεν έχει «ok» εδώ και 2× το διάστημά του = νεκρό
    # pipeline ακόμα κι αν δεν έριξε ποτέ exception (scheduler σταματημένος).
    now = datetime.now(timezone.utc)
    stale: list[str] = []
    critical = []
    for label, hb in _HEARTBEATS.items():
        if hb.get("consecutive_failures", 0) >= 3:
            critical.append(label)
            continue
        last_ok = hb.get("last_ok_at_iso")
        if last_ok:
            try:
                last_ok_dt = datetime.fromisoformat(last_ok)
                max_min = int(hb.get("max_interval_minutes") or 30)
                if (now - last_ok_dt) > timedelta(minutes=2 * max_min):
                    stale.append(label)
            except ValueError:
                pass

    # Qdrant: το wrapper επιστρέφει 0 και σε βλάβη — αν έχουμε 0 vectors το
    # matching είναι τυφλό. (Σε άδεια βάση εμφανίζεται σαν degraded — σωστό.)
    qdrant_ok = False
    qdrant_count = 0
    qdrant_error = None
    try:
        from backend.db.chroma import (
            TENDER_COLLECTION,
            get_collection,
            qdrant_last_error,
        )
        qdrant_count = get_collection(TENDER_COLLECTION).count()
        qdrant_error = qdrant_last_error()
        qdrant_ok = qdrant_count > 0 and qdrant_error is None
    except Exception:
        pass

    # Scheduler alive? Αν η start_scheduler σπάσει (όπως σήμερα), όλα τα
    # heartbeats μένουν stale — αλλά ο άμεσος έλεγχος το δείχνει αμέσως.
    scheduler_ok = False
    try:
        from backend.core.crawler.scheduler import get_scheduler

        sch = get_scheduler()
        scheduler_ok = bool(sch is not None and sch.running)
    except Exception:  # noqa: BLE001
        scheduler_ok = False

    # Current (latest run) failures must be visible even when the previous
    # run succeeded. Otherwise a KIMDIS ReadTimeout is hidden by last success.
    current_failures: list[str] = []
    try:
        from backend.db.repositories.crawler_run_repo import (
            SOURCE_ORDER,
            latest_by_source,
        )

        latest = await latest_by_source(SOURCE_ORDER)
        current_failures = [
            source for source, run in latest.items()
            if run.get("status") == "failed"
        ]
    except Exception:  # noqa: BLE001
        pass

    # ΣΗΜΑΝΤΙΚΟ: ο scheduler τρέχει ΜΟΝΟ στο scheduler process — στους web
    # workers το get_scheduler() είναι πάντα None. Άρα ΔΕΝ μπαίνει στο overall
    # (θα έκανε κάθε web worker «degraded»). Η παρακολούθηση του scheduler
    # γίνεται από τα heartbeats/crawler_runs (stale_jobs).
    overall = (mongo_ok and qdrant_ok and not critical and not stale
               and not current_failures)

    # Bounded crawl queue: backlog > 5000 σημαίνει ότι τα sweeps δεν
    # προλαβαίνουν — degraded (ο watchdog/εξωτερικοί monitors ειδοποιούν).
    pending_tenders = 0
    pending_oldest_age_minutes = None
    index_backlog = 0
    match_backlog = 0
    index_oldest_age = None
    match_oldest_age = None
    pending_match_backlog = 0
    pending_match_oldest_age = None
    try:
        from backend.db.mongo import get_db

        pending = get_db()["crawler_pending_tenders"]
        pending_tenders = await pending.count_documents({})

        async def _stage(stage: str) -> tuple[int, int | None]:
            count = await pending.count_documents({"op": stage})
            row = await pending.find_one({"op": stage},
                                         sort=[("added_at", 1)])
            added_at = (row or {}).get("added_at")
            age = None
            if added_at is not None:
                if added_at.tzinfo is None:
                    added_at = added_at.replace(tzinfo=timezone.utc)
                age = max(0, int(
                    (datetime.now(timezone.utc) - added_at).total_seconds()
                    // 60))
            return count, age

        index_backlog, index_oldest_age = await _stage("index")
        match_backlog, match_oldest_age = await _stage("match")

        pm = get_db()["pending_match_tenders"]
        pending_match_backlog = await pm.count_documents({})
        pm_oldest = await pm.find_one({}, sort=[("added_at", 1)])
        pm_added = (pm_oldest or {}).get("added_at")
        if pm_added is not None:
            if pm_added.tzinfo is None:
                pm_added = pm_added.replace(tzinfo=timezone.utc)
            pending_match_oldest_age = max(0, int(
                (datetime.now(timezone.utc) - pm_added).total_seconds()
                // 60))
        pending_oldest_age_minutes = max(
            [x for x in (index_oldest_age, match_oldest_age)
             if x is not None],
            default=None,
        )
    except Exception:
        pass
    queue_warning = bool(
        (match_oldest_age is not None
         and match_oldest_age > 30
         and match_backlog >= 100)
        or (pending_match_oldest_age is not None
            and pending_match_oldest_age > 30
            and pending_match_backlog >= 100))
    backlog = (
        match_backlog > 5000
        or pending_match_backlog > 5000
        or (match_oldest_age is not None and match_oldest_age > 60)
        or (pending_match_oldest_age is not None
            and pending_match_oldest_age > 60)
    )
    overall = overall and not backlog

    proposal_jobs = {"queued": 0, "running": 0, "failed_24h": 0,
                     "oldest_queued_minutes": None, "stale_running": 0}
    proposal_worker = {"last_seen": None, "age_seconds": None, "ok": False}
    try:
        from backend.db.mongo import get_db as _get_db
        db = _get_db()
        jobs = db["bid_proposal_jobs"]
        proposal_jobs["queued"] = await jobs.count_documents({"status": "queued"})
        proposal_jobs["running"] = await jobs.count_documents({"status": "running"})
        proposal_jobs["failed_24h"] = await jobs.count_documents({
            "status": "failed",
            "updated_at": {"$gte": now - timedelta(hours=24)},
        })
        oldest = await jobs.find_one({"status": "queued"}, sort=[("created_at", 1)])
        if oldest and oldest.get("created_at"):
            created = oldest["created_at"]
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            proposal_jobs["oldest_queued_minutes"] = max(
                0, int((now - created).total_seconds() // 60))
        proposal_jobs["stale_running"] = await jobs.count_documents({
            "status": "running",
            "updated_at": {"$lt": now - timedelta(minutes=30)},
        })
        hb = await db["service_heartbeats"].find_one({"_id": "bid_proposal_worker"})
        last = (hb or {}).get("last_seen")
        if last is not None:
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            age = max(0, int((now - last).total_seconds()))
            proposal_worker = {"last_seen": last.isoformat(),
                               "age_seconds": age, "ok": age <= 120}
    except Exception:  # noqa: BLE001
        pass
    proposal_blocked = bool(
        proposal_jobs["stale_running"]
        or (proposal_jobs["queued"] and (
            not proposal_worker["ok"]
            or (proposal_jobs["oldest_queued_minutes"] or 0) > 30))
    )
    overall = overall and not proposal_blocked

    return {
        "status": "ok" if overall else "degraded",
        "scheduler": scheduler_ok,
        "version": __version__,
        "mongo": {"ok": mongo_ok, "latency_ms": mongo_ms},
        "qdrant": {"ok": qdrant_ok, "tender_vector_count": qdrant_count,
                   "last_error": qdrant_error},
        "uptime_seconds": int((datetime.now(timezone.utc) - _STARTED_AT).total_seconds()),
        "critical_job_failures": critical,
        "current_job_failures": current_failures,
        "stale_jobs": stale,
        "crawler_pending_tenders": pending_tenders,
        "crawler_pending_oldest_age_minutes": pending_oldest_age_minutes,
        "index_backlog": index_backlog,
        "match_backlog": match_backlog,
        "pending_match_backlog": pending_match_backlog,
        "index_oldest_age_minutes": index_oldest_age,
        "match_oldest_age_minutes": match_oldest_age,
        "pending_match_oldest_age_minutes": pending_match_oldest_age,
        "crawler_queue_watch": queue_warning,
        "proposal_worker": proposal_worker,
        "proposal_jobs": proposal_jobs,
        "proposal_queue_watch": proposal_blocked,
    }


@router.get("/full")
async def full_health_dashboard(_admin: None = Depends(require_admin)) -> dict[str, Any]:
    """Full pipeline health dashboard — admin only."""
    mongo_ok = False
    mongo_ms = 0
    try:
        t0 = time.perf_counter()
        await ping()
        mongo_ms = round((time.perf_counter() - t0) * 1000)
        mongo_ok = True
    except Exception:
        pass

    # Chroma vector count
    chroma_ok = False
    chroma_count = 0
    try:
        import asyncio as _asyncio
        from backend.db.chroma import TENDER_COLLECTION, get_collection
        coll = await _asyncio.to_thread(get_collection, TENDER_COLLECTION)
        chroma_count = await _asyncio.to_thread(coll.count)
        chroma_ok = True
    except Exception:
        pass

    return {
        "status": "ok" if mongo_ok else "degraded",
        "version": __version__,
        "started_at_iso": _STARTED_AT.isoformat(),
        "uptime_seconds": int((datetime.now(timezone.utc) - _STARTED_AT).total_seconds()),
        "mongo": {"ok": mongo_ok, "latency_ms": mongo_ms},
        "chroma": {"ok": chroma_ok, "tender_vector_count": chroma_count},
        "jobs": {label: dict(hb) for label, hb in _HEARTBEATS.items()},
        "last_match_cycle": dict(_LAST_MATCH_CYCLE),
    }

