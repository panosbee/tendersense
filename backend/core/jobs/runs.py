"""Durable run ledger for every APScheduler job.

APScheduler listeners record submitted/executed/error/missed/max-instances
events in Mongo. This is the lifecycle ledger; detailed crawler stats remain in
``crawler_runs``.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

COLLECTION = "job_runs"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _event_time(event: Any) -> Any:
    when = getattr(event, "scheduled_run_time", None)
    if when is None:
        times = getattr(event, "scheduled_run_times", None)
        if isinstance(times, (list, tuple)) and times:
            when = times[0]
    return when or _now()


def _run_id(event: Any) -> str:
    job_id = str(getattr(event, "job_id", "") or "unknown")
    when = _event_time(event)
    if isinstance(when, datetime):
        stamp = when.astimezone(timezone.utc).isoformat()
    else:
        stamp = str(when)
    return f"{job_id}:{stamp}"


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value not in (None, "") else None


async def _submitted(event: Any) -> None:
    from backend.db.mongo import get_db

    now = _now()
    rid = _run_id(event)
    await get_db()[COLLECTION].update_one(
        {"_id": rid},
        {"$setOnInsert": {
            "job_id": str(getattr(event, "job_id", "") or "unknown"),
            "run_id": rid,
            "status": "running",
            "scheduled_run_time": _event_time(event),
            "submitted_at": now,
            "started_at": now,
            "created_at": now,
        }},
        upsert=True,
    )


async def _finished(event: Any, status: str, *, error: str = "") -> None:
    from backend.db.mongo import get_db

    now = _now()
    rid = _run_id(event)
    existing = await get_db()[COLLECTION].find_one(
        {"_id": rid}, {"started_at": 1, "status": 1})
    started = (existing or {}).get("started_at")
    if isinstance(started, datetime):
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        duration_ms = max(0, int((now - started).total_seconds() * 1000))
    else:
        duration_ms = None
    await get_db()[COLLECTION].update_one(
        {"_id": rid},
        {"$set": {
            "job_id": str(getattr(event, "job_id", "") or "unknown"),
            "run_id": rid,
            "status": status,
            "scheduled_run_time": _event_time(event),
            "finished_at": now,
            "duration_ms": duration_ms,
            "error": error[:1000] if error else "",
            "retval": str(getattr(event, "retval", "") or "")[:500],
        }},
        upsert=True,
    )


def _spawn(coro: Any) -> None:
    try:
        asyncio.get_running_loop().create_task(coro)
    except RuntimeError:
        logger.debug("job_runs listener outside event loop")
    except Exception as exc:  # noqa: BLE001
        logger.warning("job_runs listener spawn failed: {}", exc)


def _dispatch(event: Any) -> None:
    try:
        from apscheduler.events import (
            EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_MAX_INSTANCES,
            EVENT_JOB_MISSED, EVENT_JOB_SUBMITTED,
        )

        code = getattr(event, "code", None)
        if code == EVENT_JOB_SUBMITTED:
            _spawn(_submitted(event))
        elif code == EVENT_JOB_EXECUTED:
            _spawn(_finished(event, "succeeded"))
        elif code == EVENT_JOB_ERROR:
            err = getattr(event, "exception", None)
            if isinstance(err, asyncio.CancelledError):
                _spawn(_finished(event, "interrupted",
                                 error="cancelled during scheduler shutdown"))
            else:
                _spawn(_finished(event, "failed" if err else "succeeded",
                                 error=f"{type(err).__name__}: {err}"
                                 if err else ""))
        elif code == EVENT_JOB_MISSED:
            _spawn(_finished(event, "missed", error="missed"))
        elif code == EVENT_JOB_MAX_INSTANCES:
            _spawn(_finished(event, "skipped", error="max_instances"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("job_runs event listener failed: {}", exc)


def install(scheduler: Any) -> None:
    """Install the listener once per scheduler instance."""
    if getattr(scheduler, "_tendersense_job_runs", False):
        return
    try:
        from apscheduler.events import (
            EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_MAX_INSTANCES,
            EVENT_JOB_MISSED, EVENT_JOB_SUBMITTED,
        )

        scheduler.add_listener(
            _dispatch,
            EVENT_JOB_SUBMITTED | EVENT_JOB_EXECUTED | EVENT_JOB_ERROR
            | EVENT_JOB_MISSED | EVENT_JOB_MAX_INSTANCES,
        )
        scheduler._tendersense_job_runs = True
        logger.info("job_runs: listener installed")
    except Exception as exc:  # noqa: BLE001
        logger.warning("job_runs: listener install failed: {}", exc)


async def list_runs(*, limit: int = 100, status: str | None = None,
                    job_id: str | None = None) -> list[dict[str, Any]]:
    from backend.db.mongo import get_db

    q: dict[str, Any] = {}
    if status:
        q["status"] = status
    if job_id:
        q["job_id"] = job_id
    cur = get_db()[COLLECTION].find(q).sort("started_at", -1).limit(
        max(1, min(500, limit)))
    rows = [r async for r in cur]
    for r in rows:
        r["id"] = str(r.pop("_id"))
    return rows


async def mark_stale_runs(*, cutoff_minutes: int = 120) -> int:
    from backend.db.mongo import get_db

    cutoff = _now().replace(microsecond=0)
    from datetime import timedelta
    cutoff = cutoff - timedelta(minutes=max(10, cutoff_minutes))
    res = await get_db()[COLLECTION].update_many(
        {"status": "running", "started_at": {"$lte": cutoff}},
        {"$set": {"status": "interrupted", "finished_at": _now(),
                  "error": "interrupted by restart"}},
    )
    return int(res.modified_count or 0)
