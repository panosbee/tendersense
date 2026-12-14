"""Chat API — SSE streaming endpoint for the TenderSense Web Agent."""
from __future__ import annotations

import json
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.core.agent.service import chat_stream
from backend.core.agent.tools import get_tool_specs
from backend.db.repositories import chat_repo
from backend.deps import current_org
from backend.deps import require_active_license as get_current_user
from backend.models.user import User


router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatHistoryItem(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=8000)


class ChatPayload(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[ChatHistoryItem] = Field(default_factory=list, max_length=20)
    session_id: str | None = Field(default=None, max_length=64)
    # Surface-aware context (TenderSense=Byte, Invest=Ideal, ...)
    surface: str | None = Field(default=None, max_length=40)
    path: str | None = Field(default=None, max_length=300)
    entity: dict[str, Any] | None = None


def _sse_format(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


async def _host_org_id(request: Request, user: User):
    """Resolve the current Host org only if the user is a member."""
    try:
        from backend.db.repositories.organization_repo import is_member

        org = await current_org(request)
        if org is not None and await is_member(org["_id"], user.id):
            return org["_id"]
    except Exception:  # noqa: BLE001
        pass
    return None


async def _event_generator(
    user: User, payload: ChatPayload, session_id: str, org_id=None
) -> AsyncIterator[str]:
    history = [h.model_dump() for h in payload.history]
    yield _sse_format({"type": "session", "session_id": session_id})
    try:
        async for ev in chat_stream(
            user.id, payload.message, history=history, session_id=session_id,
            surface=payload.surface, path=payload.path, entity=payload.entity,
            org_id=org_id,
        ):
            yield _sse_format(ev)
    except Exception as e:
        yield _sse_format({"type": "error", "message": str(e)})


@router.post("/stream")
async def chat_stream_endpoint(
    payload: ChatPayload, request: Request,
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    if not payload.message.strip():
        raise HTTPException(status_code=400, detail="Empty message")
    from backend.core.usage import bump, ensure_within_limit

    await ensure_within_limit(user, "ai_actions", "ai_actions_month")
    await bump(user.id, "ai_actions")
    session_id = payload.session_id or uuid.uuid4().hex
    org_id = await _host_org_id(request, user)
    return StreamingResponse(
        _event_generator(user, payload, session_id, org_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/context")
async def get_chat_context(
    request: Request,
    surface: str | None = None,
    path: str | None = None,
    entity: str | None = None,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Το ενεργό context (TenderSense=Byte / Invest=Ideal) για το badge."""
    import json

    from backend.core.agent.context import resolve_chat_context
    from backend.db.mongo import get_db

    ent = None
    if entity:
        try:
            ent = json.loads(entity)
        except Exception:  # noqa: BLE001
            ent = None
    org_id = await _host_org_id(request, user)
    ctx = await resolve_chat_context(
        get_db(), user.id, surface=surface, path=path, entity=ent,
        org_id=org_id)
    return {"context": {k: ctx.get(k) for k in (
        "surface", "mode", "label", "subject_name", "subject_vat",
        "note", "entity", "portfolio", "catalog_products")}}


@router.get("/tools")
async def list_tools(_: User = Depends(get_current_user)) -> dict[str, Any]:
    """Inspect available agent tools (for debugging / UI)."""
    specs = get_tool_specs()
    return {
        "count": len(specs),
        "tools": [
            {
                "name": s["function"]["name"],
                "description": s["function"]["description"],
                "parameters": s["function"]["parameters"],
            }
            for s in specs
        ],
    }


@router.get("/sessions")
async def list_sessions(
    user: User = Depends(get_current_user),
    limit: int = 20,
) -> dict[str, Any]:
    """Recent chat sessions (audit log index) for the user."""
    items = await chat_repo.list_sessions(user.id, limit=limit)
    return {"total": len(items), "items": items}


@router.get("/sessions/{session_id}")
async def get_session(
    session_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Full audit log of one chat session (replayable turns)."""
    doc = await chat_repo.get_session(user.id, session_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Session not found")
    return {
        "session_id": doc.get("session_id"),
        "created_at": doc.get("created_at"),
        "updated_at": doc.get("updated_at"),
        "total_cost_eur": doc.get("total_cost_eur"),
        "events": doc.get("events") or [],
    }
