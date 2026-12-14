"""Catalog-driven source scanning coordinator.

When a user starts building or approves a catalog, source crawling should begin
immediately in the background so matches are ready by the time the user opens
the matches screen.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import httpx
from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.crawler.service import (
    crawl_all_isupplies,
    crawl_diavgeia_window,
    crawl_eshdis_window,
    crawl_kimdis_window,
)
from backend.core.jobs.runtime import run_exclusive_heavy_job
from backend.core.matching.rematch_queue import enqueue_rematch
from backend.core.matching.service import rematch_user
from backend.db.repositories import crawler_run_repo

_CATALOG_SCAN_JOBS: dict[str, dict[str, Any]] = {}
_EXPECTED_SOURCE_ERRORS = (
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _public_job(job: dict[str, Any] | None) -> dict[str, Any]:
    if not job:
        return {"status": "idle"}
    return {key: value for key, value in job.items() if key != "task" and not key.startswith("_")}


def get_catalog_source_scan_status(user_id: ObjectId | str) -> dict[str, Any]:
    return _public_job(_CATALOG_SCAN_JOBS.get(str(user_id)))


def trigger_catalog_source_scan(
    user_id: ObjectId | str,
    *,
    reason: str,
    include_sources: bool = True,
    include_rematch: bool = True,
    rematch_skus: list[str] | None = None,
) -> dict[str, Any]:
    """Start or reuse a per-user background scan/rematch job.

    ``rematch_skus``: αν δοθεί, το rematch τρέχει ΜΟΝΟ για αυτά τα SKU
    (targeted — π.χ. μετά από edit ενός προϊόντος), όχι όλο τον κατάλογο.
    """
    key = str(user_id)
    existing = _CATALOG_SCAN_JOBS.get(key)
    if existing and existing.get("status") == "running":
        existing.setdefault("reasons", []).append(reason)
        existing["include_sources"] = bool(existing.get("include_sources") or include_sources)
        if include_rematch and not existing.get("_rematch_handled"):
            # RACE FIX: το rematch block του τρέχοντος job έχει ήδη περάσει —
            # το flag στο dict δεν θα εκτελεστεί ποτέ. Αποσπασμένο rematch σε
            # δικό του task (το rematch_user κρατάει το δικό του per-user lock).
            existing["_rematch_handled"] = True
            skus = sorted(set(existing.get("rematch_skus") or []) | set(rematch_skus or [])) or None
            logger.info(
                "catalog_scan: detached rematch for user={} while scan running (reason={}) skus={}",
                user_id, reason, skus,
            )
            asyncio.create_task(_run_detached_rematch(ObjectId(str(user_id)), skus))
        return _public_job(existing)

    job: dict[str, Any] = {
        "status": "running",
        "phase": "queued",
        "reason": reason,
        "reasons": [reason],
        "include_sources": include_sources,
        "include_rematch": include_rematch,
        "rematch_skus": sorted(rematch_skus) if rematch_skus else None,
        "started_at": _now_iso(),
        "finished_at": None,
        "sources": {},
        "rematch": None,
        "error": None,
    }
    _CATALOG_SCAN_JOBS[key] = job
    job["task"] = asyncio.create_task(
        _run_catalog_source_scan(ObjectId(str(user_id)), job)
    )
    return _public_job(job)


async def _run_detached_rematch(
    user_id: ObjectId,
    skus: list[str] | None,
) -> None:
    """Rematch εκτός του scan job — για όταν το αίτημα ήρθε ενώ έτρεχε ήδη scan.

    ΔΕΝ ακουμπάει το heavy-job lock (το rematch δεν το χρειάζεται) και
    προστατεύεται από το per-user lock μέσα στο rematch_user.
    """
    from backend.core.matching.rematch_queue import enqueue_rematch

    try:
        result = await enqueue_rematch(
            user_id, skus=skus, reason="catalog_scan_detached")
        logger.info(
            "catalog_scan: detached rematch queued user={} skus={} result={}",
            user_id, skus, result,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("catalog_scan: detached rematch failed for user {}: {}", user_id, exc)


async def _run_if_not_running(
    source: str,
    job: dict[str, Any],
    action,
) -> None:
    source_state = {"status": "queued", "started_at": None, "finished_at": None}
    job["sources"][source] = source_state
    if await crawler_run_repo.has_running(source=source):
        source_state.update(status="already_running", finished_at=_now_iso())
        return

    source_state.update(status="running", started_at=_now_iso())
    try:
        result = await action()
    except _EXPECTED_SOURCE_ERRORS as exc:
        message = f"{type(exc).__name__}: {exc}".strip()
        logger.warning("catalog-triggered {} crawl temporarily failed: {}", source, message)
        source_state.update(status="failed", finished_at=_now_iso(), error=message)
        return
    except Exception as exc:  # noqa: BLE001
        logger.exception("catalog-triggered {} crawl failed: {}", source, exc)
        source_state.update(status="failed", finished_at=_now_iso(), error=str(exc))
        return
    source_state.update(status="completed", finished_at=_now_iso(), result=result)


async def _run_catalog_source_scan(
    user_id: ObjectId,
    job: dict[str, Any],
) -> None:
    settings = get_settings()
    try:
        # ── Rematch ΠΡΩΤΑ και ΧΩΡΙΣ το global heavy-job lock ──────────────
        # User-initiated (upload/approve) — δεν πρέπει να στέκεται πίσω από
        # scheduler syncs (kimdis_active κρατάει το lock 5-20 λεπτά). Οι
        # πηγές (crawls) εξακολουθούν να μοιράζονται το lock.
        if job.get("include_rematch") and not job.get("_rematch_handled"):
            job["_rematch_handled"] = True
            job["phase"] = "rematch_existing"
            try:
                job["rematch"] = {
                    "status": "running",
                    "started_at": _now_iso(),
                    "finished_at": None,
                }
                result = await enqueue_rematch(
                    user_id, skus=job.get("rematch_skus"),
                    reason="catalog_scan")
                job["rematch"].update(
                    status="queued",
                    finished_at=_now_iso(),
                    result=result,
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("catalog-triggered rematch failed for user {}: {}", user_id, exc)
                job["rematch"].update(status="failed", finished_at=_now_iso(), error=str(exc))

        if job.get("include_sources"):
            if not job.get("_exclusive_running"):
                job["_exclusive_running"] = True
                try:
                    await run_exclusive_heavy_job(
                        f"catalog_scan.{user_id}",
                        lambda: _run_catalog_source_scan(user_id, job),
                    )
                finally:
                    job.pop("_exclusive_running", None)
                return

            job["phase"] = "source_scanning"
            for source_name, action in (
                (
                    "isupplies",
                    lambda: crawl_all_isupplies(
                        listing_kind="active",
                        trigger="catalog_auto",
                    ),
                ),
                (
                    "diavgeia",
                    lambda: crawl_diavgeia_window(
                        days=settings.crawler_diavgeia_window_days,
                        fetch_details=True,
                        trigger="catalog_auto",
                    ),
                ),
                (
                    "kimdis",
                    lambda: crawl_kimdis_window(
                        days=settings.crawler_kimdis_window_days,
                        max_records=settings.crawler_kimdis_max_records,
                        fetch_details=False,
                        trigger="catalog_auto",
                    ),
                ),
                (
                    "eshdis",
                    lambda: crawl_eshdis_window(
                        days=settings.crawler_eshdis_window_days,
                        max_records=settings.crawler_eshdis_max_records,
                        trigger="catalog_auto",
                    ),
                ),
            ):
                await _run_if_not_running(source_name, job, action)

        failed_sources = [
            source for source, state in job["sources"].items()
            if state.get("status") == "failed"
        ]
        job.update(
            status="completed_with_errors" if failed_sources else "completed",
            phase="done",
            finished_at=_now_iso(),
            error=("; ".join(failed_sources) if failed_sources else None),
        )
    except asyncio.CancelledError:
        job.update(status="cancelled", phase="cancelled", finished_at=_now_iso())
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("catalog source scan coordinator failed: {}", exc)
        job.update(status="failed", phase="failed", finished_at=_now_iso(), error=str(exc))
    finally:
        job.pop("task", None)