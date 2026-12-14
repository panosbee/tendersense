"""Opportunity Command Center background refresh service."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.agents.service import (
    get_or_create_bid_no_bid_decision,
    get_or_create_compliance_matrix,
    get_or_create_draft_package,
    get_or_create_lightweight_tender_analysis,
    get_or_create_pricing_analysis,
    get_or_create_tender_analysis,
)
from backend.core.jobs.runtime import run_exclusive_heavy_job
from backend.db.mongo import get_db
from backend.db.repositories import match_repo

_REFRESH_JOBS: dict[str, dict[str, Any]] = {}
_REQUIRED_REPORTS = (
    "tender_analyzer",
    "compliance_matrix",
    "price_intelligence",
    "draft_package",
    "bid_no_bid",
)
_SHARED_REPORTS = {"tender_analyzer", "price_intelligence", "competitor_intelligence"}
_RECENT_DONE_WINDOW = timedelta(minutes=15)


def _step_timeout_seconds(kind: str) -> int:
    """Per-agent step budget — driven by settings so V4-Pro gets room to read
    the full διακήρυξη instead of dropping into the lightweight fallback."""
    s = get_settings()
    if kind == "tender_analyzer":
        return int(s.opportunities_analyzer_timeout_sec)
    return int(s.opportunities_default_step_timeout_sec)


_STEP_LABELS = {
    "tender_analyzer": "Tender Analyzer",
    "compliance_matrix": "Compliance Matrix",
    "price_intelligence": "Price Intelligence",
    "draft_package": "Draft Package",
    "competitor_intelligence": "Competitor Intelligence",
    "bid_no_bid": "Bid/No-Bid",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat()


def _serialize_value(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _serialize_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize_value(item) for item in value]
    return value


def public_refresh_job(user_id: ObjectId | str) -> dict[str, Any]:
    job = _REFRESH_JOBS.get(str(user_id))
    if not job:
        return {"status": "idle"}
    return {key: _serialize_value(value) for key, value in job.items() if key != "task"}


def _recent_completed(job: dict[str, Any] | None) -> bool:
    if not job or job.get("status") not in {"completed", "completed_with_errors"}:
        return False
    finished_raw = job.get("finished_at")
    if not isinstance(finished_raw, str):
        return False
    try:
        finished = datetime.fromisoformat(finished_raw)
    except ValueError:
        return False
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=timezone.utc)
    return _now() - finished < _RECENT_DONE_WINDOW


async def _load_refresh_targets(
    user_id: ObjectId,
    *,
    user_status: str | None,
    min_score: float,
    max_items: int,
    force: bool,
    min_ai_confidence: float = 0.85,
) -> tuple[list[dict[str, Any]], int]:
    matches, _ = await match_repo.list_for_user(
        user_id,
        user_status=user_status,
        min_score=min_score,
        tender_id=None,
        limit=500,
        skip=0,
        future_only=True,  # reports για ληγμένα = σπατάλη (323/426 ήταν ληγμένα)
    )
    best_by_tender: dict[ObjectId, dict[str, Any]] = {}
    for match in matches:
        tender_id = match.get("tender_id")
        if not isinstance(tender_id, ObjectId):
            continue
        existing = best_by_tender.get(tender_id)
        if existing is None or float(match.get("score") or 0.0) > float(existing.get("score") or 0.0):
            best_by_tender[tender_id] = match

    # Quality gate: τα preemptive reports (5 ακριβοί agents) πάνε ΜΟΝΟ σε
    # ισχυρά AI-accepted matches — τα borderline τα αναλαμβάνει το on-demand.
    targets = [
        match for match in best_by_tender.values()
        if float(match.get("ai_gate_confidence") or 0.0) >= min_ai_confidence
    ]
    targets.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
    if force:
        return targets[:max_items], 0

    tender_ids = [target["tender_id"] for target in targets]
    reports_by_tender: dict[ObjectId, set[str]] = {}
    if tender_ids:
        cursor = get_db().agent_reports.find({
            "tender_id": {"$in": tender_ids},
            "kind": {"$in": list(_REQUIRED_REPORTS)},
            "$or": [{"user_id": user_id}, {"user_id": None}],
            "status": "completed",
        })
        async for doc in cursor:
            kind = doc.get("kind")
            owner = doc.get("user_id")
            if owner == user_id or owner is None and kind in _SHARED_REPORTS:
                reports_by_tender.setdefault(doc["tender_id"], set()).add(kind)

    missing_targets: list[dict[str, Any]] = []
    ready_count = 0
    for target in targets:
        completed = reports_by_tender.get(target["tender_id"], set())
        if any(kind not in completed for kind in _REQUIRED_REPORTS):
            if len(missing_targets) < max_items:
                missing_targets.append(target)
        else:
            ready_count += 1
    return missing_targets, ready_count


async def _run_agent_step(
    kind: str,
    action: Awaitable[dict[str, Any]],
    progress: Callable[[str], None] | None,
) -> dict[str, Any]:
    if progress:
        progress(kind)
    timeout_seconds = _step_timeout_seconds(kind)
    try:
        return await asyncio.wait_for(action, timeout=timeout_seconds)
    except TimeoutError as exc:
        label = _STEP_LABELS.get(kind, kind)
        raise TimeoutError(f"{label} timed out after {timeout_seconds}s") from exc

def _low_coverage_skip(compliance: dict[str, Any]) -> bool:
    """True όταν η κάλυψη απαιτήσεων είναι πρακτικά μηδέν.

    Coverage < threshold σημαίνει ο κατάλογος του χρήστη δεν καλύπτει σχεδόν
    καμία απαίτηση — pricing/draft/bid δεν μπορούν να αλλάξουν την απόφαση.
    Το judge_fallback εξαιρείται (πιθανό σφάλμα κρίσης, όχι πραγματικό μηδέν).
    """
    if compliance.get("skipped"):
        return False
    payload = compliance.get("payload") or {}
    if payload.get("judge_fallback"):
        return False
    cov = payload.get("coverage_score")
    if cov is None:
        return False
    threshold = get_settings().opportunities_low_coverage_skip_threshold
    return float(cov) < threshold


async def _ensure_opportunity_intelligence(
    tender_id: ObjectId,
    user_id: ObjectId,
    *,
    force: bool,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    try:
        analyzer = await _run_agent_step(
            "tender_analyzer",
            get_or_create_tender_analysis(tender_id, user_id=user_id, force=force),
            progress,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "opportunity refresh analyzer fallback tender_id={}: {}",
            tender_id,
            exc,
        )
        analyzer = await get_or_create_lightweight_tender_analysis(
            tender_id,
            user_id=user_id,
            reason=str(exc),
        )
    compliance = await _run_agent_step(
        "compliance_matrix",
        get_or_create_compliance_matrix(tender_id, user_id=user_id, force=force),
        progress,
    )
    if compliance.get("skipped"):
        # Χωρίς persisted match δεν υπάρχει opportunity — ήπιο skip.
        logger.info(
            "opportunity refresh skipped tender_id={}: no matches for user",
            tender_id,
        )
        return {"skipped": True, "tender_id": str(tender_id)}
    # FUNNEL: μηδενική κάλυψη απαιτήσεων → pricing/draft/bid δεν έχουν νόημα.
    if _low_coverage_skip(compliance):
        cov = (compliance.get("payload") or {}).get("coverage_score")
        logger.info(
            "opportunity refresh: low coverage ({}) tender_id={} — "
            "skipping pricing/draft/bid",
            cov, tender_id,
        )
        return {
            "tender_id": str(tender_id),
            "reports": {
                "tender_analyzer": analyzer.get("status"),
                "compliance_matrix": compliance.get("status"),
                "price_intelligence": "skipped_low_coverage",
                "draft_package": "skipped_low_coverage",
                "bid_no_bid": "skipped_low_coverage",
            },
            "low_coverage": True,
            "fresh": any(not step.get("cached") for step in (analyzer, compliance)),
        }
    pricing = await _run_agent_step(
        "price_intelligence",
        get_or_create_pricing_analysis(tender_id, user_id=user_id, force=force),
        progress,
    )
    package = await _run_agent_step(
        "draft_package",
        get_or_create_draft_package(tender_id, user_id=user_id, force=force),
        progress,
    )
    bid = await _run_agent_step(
        "bid_no_bid",
        get_or_create_bid_no_bid_decision(
            tender_id,
            user_id=user_id,
            force=force,
            include_optional_agents=False,
        ),
        progress,
    )
    return {
        "tender_id": str(tender_id),
        "reports": {
            "tender_analyzer": analyzer.get("status"),
            "compliance_matrix": compliance.get("status"),
            "price_intelligence": pricing.get("status"),
            "draft_package": package.get("status"),
            "bid_no_bid": bid.get("status"),
        },
        "bid_decision": (bid.get("payload") or {}).get("decision"),
        "cached_bid": bool(bid.get("cached")),
        # fresh = ΕΣΤΩ ΕΝΑ report δημιουργήθηκε ΤΩΡΑ (όχι cached) —
        # αλλιώς το tender είναι αμετάβλητο (όλα cached).
        "fresh": any(not step.get("cached") for step in (analyzer, compliance, pricing, package, bid)),
    }


async def _run_refresh_job(user_id: ObjectId, job: dict[str, Any]) -> None:
    """Cross-worker lock: το ``run_exclusive_heavy_job`` είναι IN-PROCESS —
    με 3 uvicorn workers το ίδιο refresh ξεκινούσε έως 3× (διπλά reports και
    κόστος). Το DB lease (job_leases, TTL) το κάνει global."""
    from backend.core.jobs.leases import acquire_lease, make_owner, release_lease

    lease_owner = make_owner("opportunities-refresh")
    got = await acquire_lease(
        "opportunities_refresh", str(user_id), ttl_sec=3600, owner=lease_owner)
    if not got:
        logger.info(
            "opportunity refresh: lease held by another worker for user {}",
            user_id,
        )
        job.update(
            status="completed", phase="done", finished_at=_now_iso(),
            result={"coalesced": True, "reason": "lease_held_elsewhere"},
            message="Το refresh τρέχει ήδη σε άλλο worker — δεν ξεκίνησε δεύτερο.",
            error=None,
        )
        return
    try:
        await _run_refresh_job_locked(user_id, job)
    finally:
        await release_lease("opportunities_refresh", str(user_id), lease_owner)


async def _run_refresh_job_locked(user_id: ObjectId, job: dict[str, Any]) -> None:
    async def action() -> dict[str, Any]:
        targets, ready_count = await _load_refresh_targets(
            user_id,
            user_status=job["params"].get("status"),
            min_score=float(job["params"].get("min_score") or 0.0),
            max_items=int(job["params"].get("max_items") or 25),
            force=bool(job["params"].get("force")),
            min_ai_confidence=float(
                job["params"].get("min_ai_confidence") or 0.85),
        )
        job.update(total=len(targets), completed=0, failed=0, skipped=0,
                   already_ready=ready_count, unchanged=0, errors=[])
        concurrency = max(1, int(get_settings().opportunities_refresh_concurrency))
        sem = asyncio.Semaphore(concurrency)
        force = bool(job["params"].get("force"))

        async def _process_target(index: int, match: dict[str, Any]) -> None:
            tender_id = match["tender_id"]
            async with sem:
                job.update(
                    current_index=index,
                    current_tender_id=str(tender_id),
                    current_title=match.get("tender_title"),
                    phase="agent_pipeline",
                    current_report_kind=None,
                    current_step="Preparing agent pipeline",
                    current_step_started_at=_now_iso(),
                )

                def progress(kind: str) -> None:
                    job.update(
                        current_report_kind=kind,
                        current_step=_STEP_LABELS.get(kind, kind),
                        current_tender_id=str(tender_id),
                        current_title=match.get("tender_title"),
                        phase="agent_pipeline",
                        current_step_started_at=_now_iso(),
                    )

                try:
                    result = await _ensure_opportunity_intelligence(
                        tender_id,
                        user_id,
                        force=force,
                        progress=progress,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    logger.exception("opportunity refresh failed tender_id={}: {}", tender_id, exc)
                    job["failed"] += 1
                    job["errors"].append({
                        "tender_id": str(tender_id),
                        "title": match.get("tender_title"),
                        "error": str(exc),
                    })
                    return
                if result.get("skipped"):
                    job["skipped"] += 1
                    return
                if result.get("fresh"):
                    job["completed"] += 1
                else:
                    # Όλα cached — το tender είχε ήδη πλήρη reports (τα
                    # «missing» ήταν μόνο οπτικά) ή δεν άλλαξαν τα inputs.
                    job["unchanged"] += 1
                job.update(current_report_kind=None, current_step="Tender pipeline complete")

        # Tenders are independent — process several concurrently. The 5-agent
        # pipeline stays serial *within* each tender (downstream agents need the
        # analysis), but running N tenders in parallel turns a multi-hour refresh
        # into minutes.
        await asyncio.gather(*(
            _process_target(index, match)
            for index, match in enumerate(targets, start=1)
        ))
        return {
            "total": job.get("total", 0),
            "completed": job.get("completed", 0),
            "already_ready": job.get("already_ready", 0),
            "unchanged": job.get("unchanged", 0),
            "failed": job.get("failed", 0),
            "errors": job.get("errors", []),
        }

    try:
        result = await run_exclusive_heavy_job(f"opportunities.refresh.{user_id}", action)
    except asyncio.CancelledError:
        job.update(status="cancelled", phase="cancelled", finished_at=_now_iso(), error="Refresh cancelled")
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("opportunity refresh coordinator failed for user {}: {}", user_id, exc)
        job.update(status="failed", phase="failed", finished_at=_now_iso(), error=str(exc))
    else:
        status = "completed_with_errors" if result.get("failed") else "completed"
        job.update(status=status, phase="done", finished_at=_now_iso(), result=result, error=None)
    finally:
        job.pop("task", None)


def queue_opportunity_refresh(
    user_id: ObjectId | str,
    *,
    user_status: str | None = "new",
    min_score: float = 0.45,
    max_items: int = 25,
    force: bool = False,
    reason: str = "manual",
    skip_recent: bool = False,
    min_ai_confidence: float = 0.85,
) -> dict[str, Any]:
    object_id = ObjectId(str(user_id))
    key = str(object_id)
    existing = _REFRESH_JOBS.get(key)
    if existing and existing.get("status") in {"running", "cancelling"}:
        public = public_refresh_job(key)
        public["already_running"] = True
        return public
    if skip_recent and _recent_completed(existing):
        public = public_refresh_job(key)
        public["already_recent"] = True
        return public

    job: dict[str, Any] = {
        "status": "running",
        "phase": "queued",
        "reason": reason,
        "started_at": _now_iso(),
        "finished_at": None,
        "params": {
            "status": user_status,
            "min_score": min_score,
            "max_items": max_items,
            "force": force,
            "min_ai_confidence": min_ai_confidence,
        },
        "total": 0,
        "completed": 0,
        "failed": 0,
        "skipped": 0,
        "current_index": 0,
        "current_tender_id": None,
        "current_title": None,
        "current_report_kind": None,
        "current_step": None,
        "current_step_started_at": None,
        "errors": [],
        "result": None,
        "error": None,
        "message": "Γεμίζω missing Bid/No-Bid, Compliance, Pricing και Draft Package reports στο background.",
    }
    _REFRESH_JOBS[key] = job
    job["task"] = asyncio.create_task(_run_refresh_job(object_id, job))
    return public_refresh_job(key)


def cancel_opportunity_refresh(user_id: ObjectId | str) -> dict[str, Any]:
    job = _REFRESH_JOBS.get(str(user_id))
    if not job or job.get("status") not in {"running", "cancelling"}:
        return {"status": "idle"}
    task = job.get("task")
    if isinstance(task, asyncio.Task):
        task.cancel()
    job.update(status="cancelling", phase="cancelling", error="Cancellation requested")
    return public_refresh_job(user_id)
