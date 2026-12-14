"""INTEL WATCH API — keyword sets + hits (org-scoped)."""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend.core.investsense import intel_watch
from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/intel/watch", tags=["intel"])


class SetCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    keywords: list[str] = Field(default_factory=list)
    tender_id: str | None = None
    client_id: str | None = None
    intent: str | None = None
    entities: list[dict[str, Any]] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    min_credibility: float = 0.15


class ProfileDraft(BaseModel):
    text: str = Field(min_length=10, max_length=4000)


async def _org_id(request: Request, user: User) -> ObjectId:
    from backend.core.tenancy import resolve_org_for_user

    org = await resolve_org_for_user(
        request.headers.get("host", ""), user.id)
    if org is None:
        raise HTTPException(400, "Δεν βρέθηκε οργανισμός.")
    return org["_id"]


@router.get("/sets")
async def list_sets(request: Request,
                    user: User = Depends(get_current_user)) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    return {"items": await intel_watch.list_sets(get_db(), org_id)}


@router.post("/sets", status_code=201)
async def create_set(payload: SetCreate, request: Request,
                     user: User = Depends(get_current_user)) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    doc = await intel_watch.create_set(
        get_db(), org_id, name=payload.name, keywords=payload.keywords,
        tender_id=payload.tender_id, client_id=payload.client_id,
        intent=payload.intent, entities=payload.entities,
        exclusions=payload.exclusions, sources=payload.sources,
        min_credibility=payload.min_credibility, created_by=user.id)
    return intel_watch._serialize(doc)


@router.post("/profile/draft")
async def profile_draft(payload: ProfileDraft, request: Request,
                        user: User = Depends(get_current_user)
                        ) -> dict[str, Any]:
    """LLM: ελεύθερη περιγραφή → δομημένο profile (ΔΕΝ αποθηκεύει).

    Ο χρήστης εγκρίνει/επεξεργάζεται και μετά καλεί POST /sets.
    """
    org_id = await _org_id(request, user)
    return await intel_watch.draft_profile(get_db(), org_id, text=payload.text)


@router.delete("/sets/{set_id}")
async def delete_set(set_id: str, request: Request,
                     user: User = Depends(get_current_user)) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    ok = await intel_watch.delete_set(get_db(), org_id, set_id)
    if not ok:
        raise HTTPException(404, "Το keyword set δεν βρέθηκε.")
    return {"ok": True}


@router.get("/flags")
async def flags(request: Request, tender_id: str = Query(...),
                user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Read-only Intel overlay για tender (δεν αλλάζει p_win/EV)."""
    org_id = await _org_id(request, user)
    try:
        return await intel_watch.flags_for_tender(
            get_db(), org_id, tender_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/hits")
async def hits(request: Request, user: User = Depends(get_current_user),
               set_id: str | None = Query(default=None),
               limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    return {"items": await intel_watch.list_hits(
        get_db(), org_id, set_id=set_id, limit=limit)}


@router.post("/run")
async def run_now(request: Request,
                  user: User = Depends(get_current_user)) -> dict[str, Any]:
    """On-demand watch cycle — ΜΟΝΟ τα sets του org (όχι global)."""
    org_id = await _org_id(request, user)
    return await intel_watch.run_watch_cycle(get_db(), org_id=org_id)
