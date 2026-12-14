"""Drafts API — generate / list / edit / submit AI proposal drafts."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.core.ai.service import generate_draft_for_match
from backend.db.repositories import draft_repo
from backend.deps import require_active_license as get_current_user
from backend.deps import require_supplier
from backend.models.user import User


router = APIRouter(prefix="/api/drafts", tags=["drafts"])


def _serialize(doc: dict[str, Any]) -> dict[str, Any]:
    out = dict(doc)
    if "_id" in out:
        out["id"] = str(out.pop("_id"))
    for k in ("user_id", "match_id", "tender_id", "product_id"):
        if k in out and out[k] is not None:
            out[k] = str(out[k])
    return out


@router.get("")
async def list_drafts(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0),
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    items, total = await draft_repo.list_for_user(
        user.id, status=status, limit=limit, skip=skip
    )
    return {
        "total": total,
        "limit": limit,
        "skip": skip,
        "items": [_serialize(d) for d in items],
    }


class GeneratePayload(BaseModel):
    match_id: str = Field(min_length=1)
    force: bool = False


@router.post("/generate")
async def generate_draft(
    payload: GeneratePayload, user: User = Depends(require_supplier)
) -> dict[str, Any]:
    from backend.core.usage import bump, ensure_within_limit

    await ensure_within_limit(user, "ai_actions", "ai_actions_month")
    try:
        doc = await generate_draft_for_match(
            user.id, payload.match_id, force=payload.force
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    from backend.core.engagement import record as _engagement

    await bump(user.id, "ai_actions")
    await _engagement(user.id, "draft", meta={"match_id": payload.match_id})
    return _serialize(doc)


@router.get("/{draft_id}")
async def get_draft(
    draft_id: str, user: User = Depends(require_supplier)
) -> dict[str, Any]:
    doc = await draft_repo.get_for_user(user.id, draft_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Draft not found")
    return _serialize(doc)


class ChecklistPayload(BaseModel):
    label: str
    required: bool = True
    done: bool = False
    notes: str = ""


class UpdatePayload(BaseModel):
    user_edited_content: dict[str, str] | None = None
    user_price_eur: float | None = Field(default=None, ge=0.0)
    user_notes: str | None = Field(default=None, max_length=8000)
    status: Literal["draft", "edited", "approved", "submitted", "discarded"] | None = None
    checklist: list[ChecklistPayload] | None = None


@router.patch("/{draft_id}")
async def update_draft(
    draft_id: str,
    payload: UpdatePayload,
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    doc = await draft_repo.update_user_edits(
        user.id,
        draft_id,
        user_edited_content=payload.user_edited_content,
        user_price_eur=payload.user_price_eur,
        user_notes=payload.user_notes,
        status=payload.status,
        checklist=[c.model_dump() for c in payload.checklist] if payload.checklist else None,
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Draft not found")
    return _serialize(doc)


@router.delete("/{draft_id}")
async def delete_draft(
    draft_id: str, user: User = Depends(require_supplier)
) -> dict[str, str]:
    ok = await draft_repo.delete_draft(user.id, draft_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Draft not found")
    return {"status": "deleted"}
