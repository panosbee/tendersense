"""Crawler control endpoints — manual trigger + scheduler status.

Authentication: status/polling endpoints are available to any logged-in user
(the frontend pages poll them), but ALL trigger/cancel actions are admin-only.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from loguru import logger

from backend.core.crawler.catalog_scan import get_catalog_source_scan_status
from backend.core.crawler.scheduler import get_scheduler
from backend.core.crawler.service import (
    crawl_all_isupplies,
    crawl_diavgeia_window,
    crawl_eshdis_window,
    crawl_isupplies_authority,
    crawl_kimdis_window,
    enrich_pending_details,
)
from backend.core.jobs.runtime import run_exclusive_heavy_job
from backend.db.repositories import authority_repo, crawler_run_repo
from backend.deps import get_current_user, require_admin
from backend.models.user import User

router = APIRouter(prefix="/api/crawler", tags=["crawler"])

_CRAWLER_JOBS: dict[str, dict[str, Any]] = {}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _public_job(job: dict[str, Any] | None) -> dict[str, Any]:
    if not job:
        return {"status": "idle"}
    return {key: value for key, value in job.items() if key != "task"}


async def _run_crawler_job(
    source: str,
    action: Callable[[], Awaitable[dict[str, Any] | list[dict[str, Any]]]],
) -> None:
    job = _CRAWLER_JOBS[source]
    try:
        result = await run_exclusive_heavy_job(f"manual_crawler.{source}", action)
    except asyncio.CancelledError:
        job.update(status="cancelled", finished_at=_now_iso(), error="Job cancelled")
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("manual crawler job failed source={}: {}", source, exc)
        job.update(status="failed", finished_at=_now_iso(), error=str(exc))
    else:
        job.update(status="completed", finished_at=_now_iso(), result=result, error=None)
    finally:
        job.pop("task", None)


def _queue_crawler_job(
    source: str,
    *,
    params: dict[str, Any],
    message: str,
    action: Callable[[], Awaitable[dict[str, Any] | list[dict[str, Any]]]],
) -> dict[str, Any]:
    existing = _CRAWLER_JOBS.get(source)
    if existing and existing.get("status") in {"running", "cancelling"}:
        public = _public_job(existing)
        public.update(queued=True, background=True, already_running=True)
        return public
    job: dict[str, Any] = {
        "status": "running",
        "source": source,
        "params": params,
        "queued": True,
        "background": True,
        "already_running": False,
        "started_at": _now_iso(),
        "finished_at": None,
        "result": None,
        "error": None,
        "message": message,
    }
    _CRAWLER_JOBS[source] = job
    job["task"] = asyncio.create_task(_run_crawler_job(source, action))
    return _public_job(job)


async def _crawl_isupplies_manual(
    *,
    listing: str,
    max_pages: int | None,
    authority_id: str | None,
) -> dict[str, Any]:
    if authority_id:
        doc = await authority_repo.get_authority(authority_id)
        if not doc:
            raise ValueError("authority not found")
        return await crawl_isupplies_authority(doc, listing_kind=listing, max_pages=max_pages)
    return await crawl_all_isupplies(
        listing_kind=listing,
        max_pages=max_pages,
        trigger="manual_background",
    )


@router.get("/status")
async def crawler_status(_: User = Depends(get_current_user)) -> dict[str, Any]:
    sch = get_scheduler()
    if sch is None:
        return {"running": False, "jobs": []}
    return {
        "running": sch.running,
        "jobs": [
            {
                "id": j.id,
                "next_run_time": j.next_run_time.isoformat() if j.next_run_time else None,
                "trigger": str(j.trigger),
            }
            for j in sch.get_jobs()
        ],
    }


@router.get("/catalog-scan/status")
async def catalog_scan_status(user: User = Depends(get_current_user)) -> dict[str, Any]:
    return get_catalog_source_scan_status(user.id)


@router.get("/run/status")
async def crawler_run_status(
    source: str | None = Query(None),
    _: User = Depends(get_current_user),
) -> dict[str, Any]:
    if source:
        return _public_job(_CRAWLER_JOBS.get(source))
    return {"jobs": {key: _public_job(value) for key, value in _CRAWLER_JOBS.items()}}


@router.post("/run/{source}/cancel")
async def cancel_crawler_run(
    source: str,
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    job = _CRAWLER_JOBS.get(source)
    if not job or job.get("status") not in {"running", "cancelling"}:
        return {"status": "idle", "source": source}
    task = job.get("task")
    if isinstance(task, asyncio.Task):
        task.cancel()
    job.update(status="cancelling", error="Cancellation requested")
    return _public_job(job)


@router.post("/run/isupplies")
async def run_isupplies(
    listing: str = Query("active", pattern="^(active|completed)$"),
    max_pages: int | None = Query(None, ge=1, le=500),
    authority_id: str | None = Query(None),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    if authority_id and not await authority_repo.get_authority(authority_id):
        return {"error": "authority not found"}

    if not authority_id and await crawler_run_repo.has_running(source="isupplies"):
        return {
            "queued": True,
            "background": True,
            "already_running": True,
            "listing": listing,
            "authority_id": authority_id,
            "total_discovered": 0,
            "message": "Υπάρχει ήδη iSupplies crawl σε εξέλιξη.",
        }

    return _queue_crawler_job(
        "isupplies",
        params={"listing": listing, "max_pages": max_pages, "authority_id": authority_id},
        message="Το iSupplies crawl ξεκίνησε στο background.",
        action=lambda: _crawl_isupplies_manual(
            listing=listing,
            max_pages=max_pages,
            authority_id=authority_id,
        ),
    )


@router.post("/run/enrich")
async def run_enrich(
    batch_size: int = Query(40, ge=1, le=200),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    return _queue_crawler_job(
        "enrich_details",
        params={"batch_size": batch_size},
        message="Ο εμπλουτισμός λεπτομερειών ξεκίνησε στο background.",
        action=lambda: enrich_pending_details(batch_size=batch_size),
    )


@router.post("/run/diavgeia")
async def run_diavgeia(
    days: int = Query(1, ge=1, le=30),
    fetch_details: bool = Query(True),
    detail_concurrency: int = Query(8, ge=1, le=32),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    """Crawl the national Διαύγεια procurement feed for the last N days.

    `fetch_details=True` enriches each notice with budget/CPV/contract type
    via the per-ΑΔΑ detail endpoint (slower but mandatory for matching).
    """
    return _queue_crawler_job(
        "diavgeia",
        params={"days": days, "fetch_details": fetch_details, "detail_concurrency": detail_concurrency},
        message="Το Διαύγεια crawl ξεκίνησε στο background.",
        action=lambda: crawl_diavgeia_window(
            days=days,
            fetch_details=fetch_details,
            detail_concurrency=detail_concurrency,
            trigger="manual_background",
        ),
    )


@router.post("/run/kimdis")
async def run_kimdis(
    days: int = Query(1, ge=1, le=30),
    max_records: int = Query(100, ge=1, le=1000),
    fetch_details: bool = Query(False),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    """Crawl public KIMDIS notices from the official unprotected search flow."""
    return _queue_crawler_job(
        "kimdis",
        params={"days": days, "max_records": max_records, "fetch_details": fetch_details},
        message="Το ΚΗΜΔΗΣ crawl ξεκίνησε στο background.",
        action=lambda: crawl_kimdis_window(
            days=days,
            max_records=max_records,
            fetch_details=fetch_details,
            trigger="manual_background",
        ),
    )


@router.post("/run/eshdis")
async def run_eshdis(
    days: int = Query(1, ge=1, le=30),
    max_records: int = Query(50, ge=1, le=300),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    """Crawl public ESIDIS electronic tenders proven by KIMDIS metadata."""
    return _queue_crawler_job(
        "eshdis",
        params={"days": days, "max_records": max_records},
        message="Το ΕΣΗΔΗΣ crawl ξεκίνησε στο background.",
        action=lambda: crawl_eshdis_window(
            days=days,
            max_records=max_records,
            trigger="manual_background",
        ),
    )
