"""Matches API — list / detail / feedback / re-match for the current user."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field

from backend.core.agents.service import (
    get_or_create_bid_no_bid_decision,
    get_or_create_compliance_matrix,
    get_or_create_competitor_intel,
    get_or_create_draft_package,
    get_or_create_pricing_analysis,
    get_or_create_proposal_draft,
    get_or_create_tender_analysis,
)
from backend.core.matching.evidence import build_match_evidence_bundle
from backend.db.mongo import get_db
from backend.db.repositories import draft_repo, match_repo
from backend.deps import require_supplier
from backend.models.user import User


router = APIRouter(prefix="/api/matches", tags=["matches"])

REMATCH_JOBS_COLL = "rematch_web_jobs"
_STALE_MINUTES = 6


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _job_write(user_id: Any, **fields: Any) -> None:
    now = datetime.now(timezone.utc)
    await get_db()[REMATCH_JOBS_COLL].update_one(
        {"user_id": user_id},
        {"$set": {**fields, "updated_at": now},
         "$setOnInsert": {"created_at": now}},
        upsert=True)


async def _rematch_state(user_id: Any) -> dict[str, Any]:
    """Ενοποιημένο status: quick (web doc) + AI verify (heavy queue)."""
    db = get_db()
    web = await db[REMATCH_JOBS_COLL].find_one({"user_id": user_id})
    quick = (web or {}).get("quick")
    qjob = await db["rematch_queue"].find_one(
        {"user_id": user_id}, sort=[("created_at", -1)])
    status, phase, message, result, error = "idle", None, None, None, None
    if qjob:
        qs = qjob.get("status")
        if qs in ("pending", "running"):
            status, phase = "running", "ai_verify"
            message = ("AI επαλήθευση σε εξέλιξη: rerank + compatibility "
                       "gate στα κορυφαία candidates.")
        elif qs == "done":
            status, result = "completed", qjob.get("result")
        elif qs == "failed":
            status, error = "failed", qjob.get("error")
    if status == "idle" and web and web.get("status") in (
            "interrupted", "failed", "completed", "cancelled"):
        status = web.get("status")
        error = web.get("error")
        message = web.get("message")
        result = web.get("result")
    job: dict[str, Any] = {
        "status": status, "phase": phase, "message": message,
        "result": result, "error": error, "quick": quick,
    }
    if status == "running":
        prog = await db["rematch_progress"].find_one(
            {"user_id": user_id})
        if prog:
            job["progress"] = {
                "total_products": prog.get("total_products"),
                "current_product": prog.get("current_product"),
                "stage": prog.get("stage"),
                "matches_persisted": prog.get("matches_persisted"),
                "candidates_scored": prog.get("candidates_scored"),
            }
    return job


def _serialize_value(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _serialize_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_serialize_value(v) for v in value]
    return value


def _serialize(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: _serialize_value(v) for k, v in doc.items()}
    if "_id" in out:
        out["id"] = str(out.pop("_id"))
    for k in ("user_id", "tender_id", "product_id"):
        if k in out and out[k] is not None:
            out[k] = str(out[k])
    return out


def _agent_summary(report: dict[str, Any]) -> dict[str, Any]:
    payload = report.get("payload") or {}
    kind = report.get("kind")
    summary = payload.get("summary_gr") or payload.get("decision_rationale") or ""
    if kind == "deep_competitor_research" and payload.get("report_md"):
        # Το πλήρες κείμενο της έρευνας είναι markdown — το summary_gr είναι
        # μόνο teaser. Δείχνουμε ΟΛΟΚΛΗΡΟ το report.
        summary = payload["report_md"]
    if report.get("status") == "failed":
        summary = report.get("error") or payload.get("error") or summary or "Η ανάλυση απέτυχε."
    highlights: list[str] = []
    if kind == "tender_analyzer":
        score = payload.get("participation_score")
        if isinstance(score, (int, float)):
            highlights.append(f"participation {score:.0%}")
        if payload.get("required_documents"):
            highlights.append(f"docs {len(payload.get('required_documents') or [])}")
        if payload.get("killer_clauses"):
            highlights.append(f"clauses {len(payload.get('killer_clauses') or [])}")
    elif kind == "price_intelligence":
        price = payload.get("suggested_total_bid_eur")
        if isinstance(price, (int, float)):
            highlights.append(f"bid €{price:,.0f}")
        if payload.get("historical_awards"):
            highlights.append(f"awards {len(payload.get('historical_awards') or [])}")
    elif kind == "proposal_drafter":
        should = payload.get("should_participate")
        if should is not None:
            highlights.append("participate" if should else "do not participate")
        if payload.get("checklist"):
            highlights.append(f"checklist {len(payload.get('checklist') or [])}")
    elif kind == "compliance_matrix":
        score = payload.get("coverage_score")
        if isinstance(score, (int, float)):
            highlights.append(f"coverage {score:.0%}")
        if payload.get("overall_status"):
            highlights.append(str(payload.get("overall_status")))
        if payload.get("rows"):
            highlights.append(f"rows {len(payload.get('rows') or [])}")
    elif kind == "draft_package":
        if payload.get("package_status"):
            highlights.append(str(payload.get("package_status")))
        score = payload.get("coverage_score")
        if isinstance(score, (int, float)):
            highlights.append(f"coverage {score:.0%}")
        if payload.get("sections"):
            highlights.append(f"sections {len(payload.get('sections') or [])}")
    elif kind == "bid_no_bid":
        if payload.get("decision"):
            highlights.append(str(payload.get("decision")))
        score = payload.get("decision_score")
        if isinstance(score, (int, float)):
            highlights.append(f"score {score:.0%}")
        if payload.get("confidence"):
            highlights.append(str(payload.get("confidence")))
    elif kind == "competitor_intelligence":
        if payload.get("top_competitors"):
            highlights.append(f"competitors {len(payload.get('top_competitors') or [])}")
        if payload.get("market_concentration"):
            highlights.append(str(payload.get("market_concentration")))
    elif kind == "deep_competitor_research":
        citations = payload.get("citations") or []
        if citations:
            highlights.append(f"sources {len(citations)}")
        visited = payload.get("visited_urls") or []
        if visited:
            highlights.append(f"visited {len(visited)}")

    return {
        "id": str(report.get("_id")),
        "kind": kind,
        "status": report.get("status"),
        "summary": summary,
        "highlights": highlights,
        "updated_at": _serialize_value(report.get("updated_at")),
        "completed_at": _serialize_value(report.get("completed_at")),
        "error": report.get("error"),
        "usage": _serialize_value(report.get("usage") or {}),
    }


async def _run_full_intelligence(tender_id: ObjectId, user_id: ObjectId) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []

    async def _capture(kind: str, call: Any) -> None:
        try:
            await call()
        except RuntimeError as exc:
            logger.warning("match intelligence agent {} failed for tender {}: {}", kind, tender_id, exc)
            errors.append({"kind": kind, "error": str(exc)})
        except Exception as exc:
            logger.exception("match intelligence agent {} failed for tender {}", kind, tender_id)
            errors.append({"kind": kind, "error": str(exc)})

    await _capture(
        "tender_analyzer",
        lambda: get_or_create_tender_analysis(tender_id, user_id=user_id),
    )

    await asyncio.gather(
        _capture(
            "price_intelligence",
            lambda: get_or_create_pricing_analysis(tender_id, user_id=user_id),
        ),
        _capture(
            "compliance_matrix",
            lambda: get_or_create_compliance_matrix(tender_id, user_id=user_id),
        ),
        _capture(
            "competitor_intelligence",
            lambda: get_or_create_competitor_intel(tender_id, user_id=user_id),
        ),
    )
    blocking_failures = {err["kind"] for err in errors} & {"tender_analyzer", "price_intelligence"}
    if not blocking_failures:
        await _capture(
            "proposal_drafter",
            lambda: get_or_create_proposal_draft(tender_id, user_id=user_id),
        )
        await _capture(
            "draft_package",
            lambda: get_or_create_draft_package(tender_id, user_id=user_id),
        )
        await _capture(
            "bid_no_bid",
            lambda: get_or_create_bid_no_bid_decision(tender_id, user_id=user_id),
        )
    return errors


# ── Background intelligence runner ─────────────────────────────────────────
# Το πλήρες pipeline κρατάει 5-8 λεπτά — το τρέχουμε BACKGROUND και το UI
# poll-άρει, αντί να κολλάει το HTTP request (client timeouts, «φόρτωση»
# για πάντα). Ένα job ανά match· το δεύτερο αίτημα βλέπει intel_running.
_INTEL_JOBS: dict[str, dict[str, Any]] = {}


def _intel_job_status(match_id: str) -> dict[str, Any]:
    job = _INTEL_JOBS.get(match_id)
    if not job:
        return {"running": False}
    return {
        "running": job.get("running", False),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "errors": job.get("errors") or [],
    }


def _start_intelligence_background(match_id: str, tender_id: ObjectId, user_id: ObjectId) -> None:
    if _INTEL_JOBS.get(match_id, {}).get("running"):
        return

    job: dict[str, Any] = {
        "running": True,
        "started_at": _now_iso(),
        "finished_at": None,
        "errors": [],
    }
    _INTEL_JOBS[match_id] = job

    async def _runner() -> None:
        try:
            errors = await _run_full_intelligence(tender_id, user_id)
            job["errors"] = errors or []
        except Exception as exc:  # noqa: BLE001
            logger.exception("background intelligence failed for match {}: {}", match_id, exc)
            job["errors"] = [{"kind": "pipeline", "error": str(exc)}]
        finally:
            job["running"] = False
            job["finished_at"] = _now_iso()

    job["task"] = asyncio.create_task(_runner())


@router.get("")
async def list_matches(
    status: str | None = Query(default=None),
    min_score: float = Query(default=0.0, ge=0.0, le=1.0),
    tender_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0),
    sort: str = Query(default="score", pattern="^(score|deadline|value)$"),
    authority: str | None = Query(default=None, max_length=120),
    region: str | None = Query(default=None, max_length=80),
    source: str | None = Query(default=None, max_length=40),
    cpv_prefix: str | None = Query(default=None, max_length=8),
    value_min: float | None = Query(default=None, ge=0),
    value_max: float | None = Query(default=None, ge=0),
    deadline_days: int | None = Query(default=None, ge=1, le=730),
    q: str | None = Query(default=None, max_length=120),
    product_kind: str | None = Query(default=None, pattern="^(product|service)$"),
    include_expired: bool = Query(default=False),
    unique_tenders: bool = Query(default=True),
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    tid = None
    if tender_id:
        from bson import ObjectId
        if not ObjectId.is_valid(tender_id):
            raise HTTPException(status_code=400, detail="invalid tender_id")
        tid = ObjectId(tender_id)
    # Enterprise floor προφίλ: default φίλτρο αξίας όταν ο χρήστης δεν έδωσε
    # δικό του value_min. value_min=0 → ρητά «όλα».
    floor = None
    if value_min is None and getattr(user, "min_contract_value_eur", None):
        floor = float(user.min_contract_value_eur)
    items, total = await match_repo.list_for_user(
        user.id, user_status=status, min_score=min_score,
        tender_id=tid, limit=limit, skip=skip, sort=sort,
        authority=authority, region=region, source=source,
        cpv_prefix=cpv_prefix, value_min=value_min, value_max=value_max,
        floor_value_min=floor,
        deadline_days=deadline_days, q=q, product_kind=product_kind,
        future_only=not include_expired, unique_tenders=unique_tenders,
    )
    return {
        "total": total,
        "limit": limit,
        "skip": skip,
        "floor_value_min_eur": floor,
        "items": [_serialize(d) for d in items],
    }


@router.get("/stats")
async def stats(user: User = Depends(require_supplier)) -> dict[str, int]:
    return await match_repo.stats_for_user(user.id)


@router.get("/rematch/status")
async def rematch_status(user: User = Depends(require_supplier)) -> dict[str, Any]:
    return await _rematch_state(user.id)


@router.post("/rematch/cancel")
async def cancel_rematch(user: User = Depends(require_supplier)) -> dict[str, Any]:
    res = await get_db()["rematch_queue"].update_one(
        {"user_id": user.id, "status": {"$in": ["pending", "running"]}},
        {"$set": {"status": "cancelled", "error": "cancelled by user",
                  "updated_at": datetime.now(timezone.utc)}})
    await _job_write(user.id, status="cancelled",
                     error="Cancellation requested")
    state = await _rematch_state(user.id)
    return {"cancelled": bool(res.modified_count), **state}


@router.post("/rematch")
async def rematch(user: User = Depends(require_supplier)) -> dict[str, Any]:
    """Stage 0 quick (sync) + Stage 1-2 AI verify (heavy queue)."""
    from backend.core.matching.quick_match import quick_match_user
    from backend.core.matching.rematch_queue import enqueue_rematch

    quick = await quick_match_user(user.id)
    await _job_write(
        user.id, status="running", phase="ai_verify", quick=quick,
        started_at=_now_iso(), finished_at=None, result=None, error=None,
        message="Quick match ολοκληρώθηκε — AI επαλήθευση σε εξέλιξη.")
    existing = await get_db()["rematch_queue"].find_one(
        {"user_id": user.id, "status": {"$in": ["pending", "running"]}})
    if not existing:
        await enqueue_rematch(user.id, reason="ai_verify")
    return await _rematch_state(user.id)


@router.get("/{match_id}")
async def get_match(
    match_id: str, user: User = Depends(require_supplier)
) -> dict[str, Any]:
    doc = await match_repo.get_for_user(user.id, match_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Match not found")
    # 📊 IMPLICIT LABEL: το άνοιγμα της λεπτομέρειας = σήμα ενδιαφέροντος.
    # Χωρίς αυτό, το learning-to-rank δεν έχει training data (τα labels
    # χάνονταν!). Fail-safe — ποτέ δεν σπάει τη ροή.
    from backend.core.engagement import record as _engagement

    await _engagement(user.id, "view", source="match",
                      source_id=str(doc.get("_id")),
                      meta={"product_id": str(doc.get("product_id") or ""),
                            "tender": doc.get("tender_source_id")})
    return _serialize(doc)


@router.get("/{match_id}/intelligence")
async def get_match_intelligence(
    match_id: str,
    run_missing: bool = Query(True),
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    """Match evidence bundle for the inbox detail panel.

    By default this uses cached DeepSeek V4-Pro agent reports, creating any
    missing reports on demand. Το πλήρες pipeline τρέχει BACKGROUND —
    το response επιστρέφει άμεσα με ``intel_running=true`` και το UI
    poll-άρει μέχρι ``intel_running=false``.
    """
    doc = await match_repo.get_for_user(user.id, match_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Match not found")

    if run_missing and not _INTEL_JOBS.get(match_id, {}).get("running"):
        _start_intelligence_background(match_id, doc["tender_id"], user.id)

    draft = await draft_repo.get_by_match(user.id, doc["_id"])
    db = get_db()
    reports_cursor = (
        db.agent_reports
        .find({
            "tender_id": doc["tender_id"],
            "$or": [{"user_id": user.id}, {"user_id": None}],
        })
        .sort("updated_at", -1)
    )
    reports = [_agent_summary(report) async for report in reports_cursor]
    evidence = await build_match_evidence_bundle(doc)
    tender_context = None
    try:
        from backend.core.investsense.tender_facts import build_tender_context

        tender_context = await build_tender_context(db, doc["tender_id"])
    except Exception:  # noqa: BLE001
        pass
    graph_evidence = None
    try:
        from backend.core.graph.match_evidence import build_match_graph_evidence

        graph_evidence = await build_match_graph_evidence(db, doc)
    except Exception:  # noqa: BLE001
        pass
    job = _intel_job_status(match_id)
    return {
        "match": _serialize(doc),
        "draft": _serialize(draft) if draft else None,
        "agent_reports": reports,
        "agent_errors": job.get("errors") or [],
        "evidence": _serialize_value(evidence),
        "graph_evidence": _serialize_value(graph_evidence),
        "tender_context": _serialize_value(tender_context),
        "intel_running": job.get("running", False),
    }


class FeedbackPayload(BaseModel):
    user_status: Literal[
        "new", "interested", "dismissed", "drafted", "submitted", "won", "lost"
    ] | None = None
    user_notes: str | None = Field(default=None, max_length=4000)


@router.post("/{match_id}/feedback")
async def submit_feedback(
    match_id: str,
    payload: FeedbackPayload,
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    prev = await match_repo.get_for_user(user.id, match_id)
    doc = await match_repo.update_user_feedback(
        user.id,
        match_id,
        user_status=payload.user_status,
        user_notes=payload.user_notes,
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Match not found")
    from backend.core.engagement import record as _engagement

    await _engagement(
        user.id, "status",
        source=doc.get("tender_source"), source_id=doc.get("tender_source_id"),
        meta={"status": payload.user_status},
    )
    # Φ1.4: append-only label log για τον μελλοντικό LTR matcher — μόνο
    # ΠΡΑΓΜΑΤΙΚΕΣ αλλαγές (thumbs up/down, dropdown, ανακλήσεις).
    if payload.user_status:
        from backend.db.repositories import match_feedback_repo

        await match_feedback_repo.record_event(
            user_id=user.id,
            match=doc,
            prev_status=(prev or {}).get("user_status"),
            new_status=payload.user_status,
        )
    # Φ0.4: το feedback αλλάζει το few-shot context του gate — ακυρώνουμε
    # την cached απόφαση του ζεύγους ώστε να ξανα-αξιολογηθεί φρέσκα.
    if payload.user_status in ("dismissed", "interested", "won", "lost"):
        try:
            from backend.core.ai.match_gate import invalidate_gate_cache_for

            await invalidate_gate_cache_for(
                doc.get("product_id"), doc.get("tender_source") or "", doc.get("tender_source_id") or ""
            )
        except Exception:  # noqa: BLE001
            pass
    return _serialize(doc)


class OutcomePayload(BaseModel):
    won: bool
    our_price: float | None = Field(default=None, ge=0)
    winner_price: float | None = Field(default=None, ge=0)


@router.post("/{match_id}/outcome")
async def submit_outcome(
    match_id: str,
    payload: OutcomePayload,
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    """Καταχώρηση έκβασης προσφοράς — Ο ΠΑΡΟΝΟΜΑΣΤΗΣ του σφονδύλου.

    Η καταχώριση ξεκλειδώνει το benchmark της κατηγορίας (ρήτη ανταλλαγή).
    """
    from backend.db.repositories import bid_outcome_repo

    doc = await match_repo.get_for_user(user.id, match_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Match not found")

    cpv6 = None
    tender = await get_db().tenders.find_one(
        {"_id": doc.get("tender_id")},
        {"cpv_codes": 1, "estimated_value_eur": 1, "region": 1,
         "procedure_type": 1, "procedure": 1})
    features = {
        "match_score": doc.get("score"),
        "tender_value_eur": (tender or {}).get("estimated_value_eur"),
        "tender_region": (tender or {}).get("region"),
        "tender_procedure": ((tender or {}).get("procedure_type")
                             or (tender or {}).get("procedure")),
        "tender_cpv_codes": (tender or {}).get("cpv_codes") or [],
        "product_sku": doc.get("product_sku"),
        "product_name": doc.get("product_name"),
        "authority": doc.get("tender_authority_name"),
    }
    if tender:
        for code in tender.get("cpv_codes") or []:
            digits = "".join(ch for ch in str(code) if ch.isdigit())
            if len(digits) >= 6:
                cpv6 = digits[:6]
                break

    await bid_outcome_repo.ensure_indexes()
    await bid_outcome_repo.upsert_outcome(
        user_id=user.id,
        match_id=doc["_id"],
        tender_adam=doc.get("tender_source_id"),
        tender_id=doc.get("tender_id"),
        cpv6=cpv6,
        authority_name=doc.get("tender_authority_name"),
        our_price=payload.our_price,
        winner_price=payload.winner_price,
        won=payload.won,
        features=features,
    )
    count = await bid_outcome_repo.count_for_user(user.id)
    return {"ok": True, "outcomes_recorded": count, "cpv6": cpv6}
