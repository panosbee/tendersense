"""Link hypothesis API — LLM-proposed, deterministic-first, human-reviewed."""

from __future__ import annotations

from typing import Annotated, Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend.core.investsense.link_hypotheses import service
from backend.db.mongo import get_db
from backend.deps import require_feature
from backend.models.user import User

router = APIRouter(prefix="/api/intel/link-hypotheses", tags=["intel"])

FindingsUser = Annotated[User, Depends(require_feature("intel_findings"))]


class RunIn(BaseModel):
    afm: str = Field(min_length=9, max_length=20)
    force: bool = False


class ReviewIn(BaseModel):
    decision: str = Field(pattern="^(accept|reject)$")
    note: str = Field(default="", max_length=1000)


async def _org_id(request: Request, user: User) -> ObjectId:
    from backend.core.tenancy import resolve_org_for_user

    org = await resolve_org_for_user(
        request.headers.get("host", ""), user.id)
    if org is None:
        raise HTTPException(400,
                            "Δεν βρέθηκε οργανισμός για τα link hypotheses.")
    return org["_id"]


@router.get("")
async def list_hypotheses(
    request: Request,
    user: FindingsUser,
    status: str | None = Query(default=None, max_length=20),
    finding_type: str | None = Query(default=None, alias="type", max_length=40),
    limit: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    try:
        items = await service.list_hypotheses(
            get_db(), org_id, status=status,
            hypothesis_type=finding_type, limit=limit)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"items": items, "count": len(items)}


@router.get("/summary")
async def hypotheses_summary(
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    return await service.summary(get_db(), org_id)


@router.get("/{hypothesis_id}")
async def get_hypothesis(
    hypothesis_id: str,
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    try:
        item = await service.get_hypothesis(
            get_db(), org_id, hypothesis_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if item is None:
        raise HTTPException(404, "Το link hypothesis δεν βρέθηκε.")
    return item


@router.post("/run")
async def run_link_hypotheses(
    payload: RunIn,
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    return await service.run_new_entity_old_network(
        get_db(), org_id, payload.afm, force=payload.force)


@router.post("/run-shared-ownership")
async def run_shared_ownership(
    payload: RunIn,
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    return await service.run_shared_ownership(
        get_db(), org_id, payload.afm, force=payload.force)


@router.post("/run-authority-rotation")
async def run_authority_rotation(
    payload: RunIn,
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    return await service.run_authority_rotation(
        get_db(), org_id, payload.afm, force=payload.force)


@router.post("/{hypothesis_id}/review")
async def review_hypothesis(
    hypothesis_id: str,
    payload: ReviewIn,
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    try:
        item = await service.review_hypothesis(
            get_db(), org_id, hypothesis_id,
            decision=payload.decision, note=payload.note,
            reviewer_id=user.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if item is None:
        raise HTTPException(404, "Το link hypothesis δεν βρέθηκε.")
    return item
