"""Catalog Ingestion API β€” 3-mode onboarding endpoints."""
from __future__ import annotations

import asyncio
from typing import Annotated

from bson import ObjectId
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field, HttpUrl

from backend.config import get_settings
from backend.core.crawler.catalog_scan import trigger_catalog_source_scan
from backend.core.ingestion.chat_extractor import ChatTurn
from backend.core.ingestion.service import (
    approve_session,
    create_chat_session,
    create_pdf_session,
    create_website_session,
    get_session,
    run_chat_session,
    run_pdf_session,
    run_website_session,
)
from backend.deps import require_active_license as get_current_user
from backend.models.ingestion import (
    ApprovalRequest,
    IngestionPreviewResponse,
    IngestionStartResponse,
)
from backend.models.user import User

router = APIRouter(prefix="/api/ingestion", tags=["ingestion"])


# β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€ Mode A: PDF β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€

@router.post("/pdf", response_model=IngestionStartResponse)
async def ingest_pdf(
    files: list[UploadFile] = File(..., description="One or more PDF files"),
    user: User = Depends(get_current_user),
) -> IngestionStartResponse:
    if not files:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "At least one file required")

    settings = get_settings()
    payload: list[tuple[str, bytes]] = []
    for f in files:
        if not (f.filename or "").lower().endswith(".pdf"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Not a PDF: {f.filename}")
        data = await f.read()
        if len(data) > settings.ingestion_max_file_mb * 1024 * 1024:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                                f"{f.filename} exceeds {settings.ingestion_max_file_mb}MB")
        payload.append((f.filename or "upload.pdf", data))

    session = await create_pdf_session(ObjectId(str(user.id)), payload)
    trigger_catalog_source_scan(
        user.id,
        reason="ingestion_started:pdf",
        include_sources=False,
        include_rematch=False,
    )
    from loguru import logger as _logger

    async def _runner() -> None:
        try:
            await run_pdf_session(session)
        except Exception as exc:  # noqa: BLE001
            _logger.exception("Background PDF session failed: {}", exc)

    if session.status != "failed":
        asyncio.create_task(_runner())
    return IngestionStartResponse(
        session_id=str(session.id), mode=session.mode, status=session.status
    )


# β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€ Mode B: Website β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€

class WebsiteIngestRequest(BaseModel):
    url: HttpUrl


@router.post("/website", response_model=IngestionStartResponse)
async def ingest_website(
    payload: WebsiteIngestRequest,
    user: User = Depends(get_current_user),
    force: bool = False,
) -> IngestionStartResponse:
    from backend.db.mongo import get_db as _gdb
    from datetime import datetime, timedelta, timezone
    url_str = str(payload.url)

    # 0) Cache: reuse existing session for the same user+url unless force=True
    #    - finished sessions (review/approved): always reuse
    #    - in-progress sessions (normalizing/extracting): reuse if updated recently OR if raw_text persisted
    if not force:
        # First: prefer a completed (review/approved) session
        existing = await _gdb().ingestion_sessions.find_one(
            {
                "user_id": ObjectId(str(user.id)),
                "mode": "website",
                "source_url": url_str,
                "status": {"$in": ["review", "approved"]},
                "deleted_at": None,
            },
            sort=[("_id", -1)],
        )
        if existing:
            return IngestionStartResponse(
                session_id=str(existing["_id"]),
                mode=existing.get("mode", "website"),
                status=existing.get("status", "review"),
            )
        # Otherwise: an in-flight session that's still active (updated <5 min ago) β€” keep polling it
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=5)
        running = await _gdb().ingestion_sessions.find_one(
            {
                "user_id": ObjectId(str(user.id)),
                "mode": "website",
                "source_url": url_str,
                "status": {"$in": ["normalizing", "extracting", "uploading"]},
                "deleted_at": None,
                "progress_updated_at": {"$gte": cutoff},
            },
            sort=[("_id", -1)],
        )
        if running:
            return IngestionStartResponse(
                session_id=str(running["_id"]),
                mode=running.get("mode", "website"),
                status=running.get("status", "normalizing"),
            )

    # 1) Create empty session synchronously so the client gets the id immediately
    session = await create_website_session(ObjectId(str(user.id)), url_str)
    trigger_catalog_source_scan(
        user.id,
        reason="ingestion_started:website",
        include_sources=False,
        include_rematch=False,
    )
    # 2) Run the actual crawl + LLM pipeline in the background; the client polls
    #    /api/ingestion/sessions/{id} for live progress.
    import asyncio
    from loguru import logger as _logger

    async def _runner():
        try:
            await run_website_session(session)
        except Exception as exc:  # noqa: BLE001
            _logger.exception("Background website session failed: {}", exc)

    asyncio.create_task(_runner())
    return IngestionStartResponse(
        session_id=str(session.id), mode=session.mode, status=session.status
    )


# β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€ Mode C: Chat β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€

class ChatIngestTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=8000)


class ChatIngestRequest(BaseModel):
    turns: list[ChatIngestTurn] = Field(min_length=1, max_length=20)


@router.post("/chat", response_model=IngestionStartResponse)
async def ingest_chat(
    payload: ChatIngestRequest,
    user: User = Depends(get_current_user),
) -> IngestionStartResponse:
    turns = [ChatTurn(role=t.role, content=t.content) for t in payload.turns]
    session = await create_chat_session(ObjectId(str(user.id)), turns)

    # awaiting_answers = ΞΏ agent Ξ­ΞΊΞ±Ξ½Ξµ clarifying ΞµΟΟ‰Ο„Ξ®ΟƒΞµΞΉΟ‚ ΞΊΞ±ΞΉ Ο€ΞµΟΞΉΞΌΞ­Ξ½ΞµΞΉ β€”
    # Ξ”Ξ•Ξ Ο„ΟΞ­Ο‡ΞµΞΉ ΞΏΟΟ„Ξµ scan ΞΏΟΟ„Ξµ normalize ΞΌΞ­Ο‡ΟΞΉ Ο„ΞΏΞ½ 2ΞΏ Ξ³ΟΟΞΏ.
    if session.status not in ("failed", "awaiting_answers"):
        trigger_catalog_source_scan(
            user.id,
            reason="ingestion_started:chat",
            include_sources=False,
            include_rematch=False,
        )

        from loguru import logger as _logger

        async def _runner() -> None:
            try:
                await run_chat_session(session)
            except Exception as exc:  # noqa: BLE001
                _logger.exception("Background chat session failed: {}", exc)

        asyncio.create_task(_runner())

    return IngestionStartResponse(
        session_id=str(session.id), mode=session.mode, status=session.status
    )


# β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€ Preview / approve β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€

class GemiIngestRequest(BaseModel):
    afm: str = Field(min_length=9, max_length=9)


@router.post("/gemi", response_model=IngestionStartResponse)
async def ingest_gemi(
    payload: GemiIngestRequest,
    user: User = Depends(get_current_user),
) -> IngestionStartResponse:
    """🏢 GEMI Autopilot — ΑΦΜ → ΚΑΔ+σκοπός → σχέδιο καταλόγου (review flow!)."""
    from backend.core.ingestion.service import create_gemi_session

    session = await create_gemi_session(ObjectId(str(user.id)), payload.afm)
    return IngestionStartResponse(
        session_id=str(session.id), mode=session.mode, status=session.status
    )


@router.get("/sessions/{session_id}", response_model=IngestionPreviewResponse)
async def preview_session(
    session_id: str,
    user: User = Depends(get_current_user),
) -> IngestionPreviewResponse:
    session = await get_session(session_id, ObjectId(str(user.id)))
    if not session:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    return IngestionPreviewResponse(
        session_id=str(session.id),
        status=session.status,
        drafts=session.drafts,
        clarifying_questions=session.clarifying_questions,
        total_cost_eur=session.total_cost_eur,
        raw_text_chars=session.raw_text_chars,
        source_chunk_count=session.source_chunk_count,
        source_embedding_count=session.source_embedding_count,
        error_message=session.error_message,
        progress_phase=session.progress_phase,
        progress_pages_done=session.progress_pages_done,
        progress_pages_total=session.progress_pages_total,
        progress_current_url=session.progress_current_url,
        progress_message=session.progress_message,
        pages_crawled=session.pages_crawled,
    )


class ApprovalResponse(BaseModel):
    session_id: str
    saved_products: int
    status: str


@router.post("/sessions/{session_id}/approve", response_model=ApprovalResponse)
async def approve(
    session_id: str,
    payload: ApprovalRequest,
    user: User = Depends(get_current_user),
) -> ApprovalResponse:
    try:
        session, saved = await approve_session(
            session_id, ObjectId(str(user.id)),
            approved_skus=payload.approved_skus, edits=payload.edits,
        )
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from None
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None

    return ApprovalResponse(
        session_id=str(session.id),
        saved_products=len(saved),
        status=session.status,
    )


# β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€ Portfolio: list user's recent sessions β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€β”€

class IngestionSessionSummary(BaseModel):
    session_id: str
    mode: str
    status: str
    source_url: str | None = None
    file_names: list[str] = Field(default_factory=list)
    drafts_count: int = 0
    approved_count: int = 0
    pages_crawled: int = 0
    created_at: str | None = None
    progress_updated_at: str | None = None
    progress_phase: str | None = None
    progress_pages_done: int = 0
    progress_pages_total: int = 0


class IngestionSessionListResponse(BaseModel):
    sessions: list[IngestionSessionSummary]


@router.get("/sessions", response_model=IngestionSessionListResponse)
async def list_sessions(
    user: User = Depends(get_current_user),
    limit: int = 20,
) -> IngestionSessionListResponse:
    """Ξ›Ξ―ΟƒΟ„Ξ± Ξ±Ο€Ο Ο„ΞΉΟ‚ Ο€ΟΟΟƒΟ†Ξ±Ο„ΞµΟ‚ ingestion sessions Ο„ΞΏΟ… Ο‡ΟΞ®ΟƒΟ„Ξ· β€” Ξ³ΞΉΞ± Ο„ΞΏ portfolio panel Ο„ΞΏΟ… wizard."""
    from backend.db.mongo import get_db as _gdb

    cur = _gdb().ingestion_sessions.find(
        {"user_id": ObjectId(str(user.id)), "deleted_at": None},
        {
            "mode": 1, "status": 1, "source_url": 1, "uploaded_files": 1,
            "drafts": 1, "user_approved_count": 1, "pages_crawled": 1,
            "created_at": 1, "progress_updated_at": 1, "progress_phase": 1,
            "progress_pages_done": 1, "progress_pages_total": 1,
        },
    ).sort([("_id", -1)]).limit(max(1, min(limit, 100)))

    out: list[IngestionSessionSummary] = []
    async for s in cur:
        files = s.get("uploaded_files") or []
        out.append(IngestionSessionSummary(
            session_id=str(s["_id"]),
            mode=s.get("mode", "?"),
            status=s.get("status", "?"),
            source_url=s.get("source_url"),
            file_names=[f.get("filename", "") for f in files if isinstance(f, dict)],
            drafts_count=len(s.get("drafts") or []),
            approved_count=int(s.get("user_approved_count") or 0),
            pages_crawled=int(s.get("pages_crawled") or 0),
            created_at=(s.get("created_at").isoformat() if s.get("created_at") else None),
            progress_updated_at=(s.get("progress_updated_at").isoformat() if s.get("progress_updated_at") else None),
            progress_phase=s.get("progress_phase"),
            progress_pages_done=int(s.get("progress_pages_done") or 0),
            progress_pages_total=int(s.get("progress_pages_total") or 0),
        ))
    return IngestionSessionListResponse(sessions=out)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_session(
    session_id: str,
    user: User = Depends(get_current_user),
) -> Response:
    """Ξ‘ΟΟ‡ΞµΞΉΞΏΞΈΞ­Ο„Ξ·ΟƒΞ· session Ο„ΞΏΟ… Ο‡ΟΞ®ΟƒΟ„Ξ· Ο‡Ο‰ΟΞ―Ο‚ Ο†Ο…ΟƒΞΉΞΊΞ® Ξ΄ΞΉΞ±Ξ³ΟΞ±Ο†Ξ® raw evidence."""
    from backend.db.mongo import get_db as _gdb
    from backend.models.base import utcnow
    try:
        oid = ObjectId(session_id)
    except Exception:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid session id") from None

    now = utcnow()
    res = await _gdb().ingestion_sessions.update_one(
        {"_id": oid, "user_id": ObjectId(str(user.id)), "deleted_at": None},
        {"$set": {"status": "discarded", "deleted_at": now, "updated_at": now}},
    )
    if res.matched_count == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/sessions/cleanup-failed", response_model=dict)
async def cleanup_failed_sessions(
    user: User = Depends(get_current_user),
) -> dict:
    """Ξ‘ΟΟ‡ΞµΞΉΞΏΞΈΞ­Ο„Ξ·ΟƒΞ· ΟΞ»Ο‰Ξ½ Ο„Ο‰Ξ½ failed sessions Ο„ΞΏΟ… Ο‡ΟΞ®ΟƒΟ„Ξ· Ο‡Ο‰ΟΞ―Ο‚ Ο†Ο…ΟƒΞΉΞΊΞ® Ξ΄ΞΉΞ±Ξ³ΟΞ±Ο†Ξ®."""
    from backend.db.mongo import get_db as _gdb
    from backend.models.base import utcnow
    now = utcnow()
    res = await _gdb().ingestion_sessions.update_many(
        {"user_id": ObjectId(str(user.id)), "status": "failed", "deleted_at": None},
        {"$set": {"status": "discarded", "deleted_at": now, "updated_at": now}},
    )
    return {"deleted": res.modified_count}
