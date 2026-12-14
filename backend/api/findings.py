"""Intel findings API — org-scoped, read-only intelligence findings."""

from __future__ import annotations

from typing import Annotated, Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend.core.investsense.findings import service
from backend.core.investsense.findings.models import FINDING_TYPES
from backend.db.mongo import get_db
from backend.deps import require_feature
from backend.models.user import User

router = APIRouter(prefix="/api/intel/findings", tags=["intel"])

FindingsUser = Annotated[User, Depends(require_feature("intel_findings"))]


class FeedbackIn(BaseModel):
    useful: bool | None = None
    confirmed: bool | None = None
    reason: str = Field(default="", max_length=1000)


class StatusIn(BaseModel):
    status: str = Field(min_length=3, max_length=20)
    note: str = Field(default="", max_length=1000)


class RunIn(BaseModel):
    type: str = Field(default="cash_stress", max_length=40)
    afm: str = Field(min_length=9, max_length=20)
    force: bool = False


async def _org_id(request: Request, user: User) -> ObjectId:
    from backend.core.tenancy import resolve_org_for_user

    org = await resolve_org_for_user(
        request.headers.get("host", ""), user.id)
    if org is None:
        raise HTTPException(400, "Δεν βρέθηκε οργανισμός για τα findings.")
    return org["_id"]


@router.get("")
async def list_findings(
    request: Request,
    user: FindingsUser,
    status: str | None = Query(default=None, max_length=20),
    finding_type: str | None = Query(default=None, alias="type", max_length=40),
    severity: str | None = Query(default=None, max_length=20),
    afm: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    try:
        items = await service.list_findings(
            get_db(), org_id, status=status, finding_type=finding_type,
            severity=severity, afm=afm, limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"items": items, "count": len(items)}


@router.get("/summary")
async def findings_summary(
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    return await service.summary(get_db(), org_id)


@router.get("/{finding_id}")
async def get_finding(
    finding_id: str,
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    try:
        item = await service.get_finding(get_db(), org_id, finding_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if item is None:
        raise HTTPException(404, "Το finding δεν βρέθηκε.")
    return item


@router.post("/{finding_id}/feedback")
async def feedback(
    finding_id: str,
    payload: FeedbackIn,
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    try:
        item = await service.set_feedback(
            get_db(), org_id, finding_id,
            useful=payload.useful, confirmed=payload.confirmed,
            reason=payload.reason, analyst_id=user.id,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if item is None:
        raise HTTPException(404, "Το finding δεν βρέθηκε.")
    return item


@router.post("/{finding_id}/status")
async def update_status(
    finding_id: str,
    payload: StatusIn,
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    try:
        item = await service.set_status(
            get_db(), org_id, finding_id, payload.status, note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if item is None:
        raise HTTPException(404, "Το finding δεν βρέθηκε.")
    return item


@router.post("/run")
async def run_findings(
    payload: RunIn,
    request: Request,
    user: FindingsUser,
) -> dict[str, Any]:
    if payload.type not in FINDING_TYPES:
        raise HTTPException(400, "Μη έγκυρος τύπος finding.")
    org_id = await _org_id(request, user)
    runner = {
        "cash_stress": service.run_cash_stress,
        "conflict_of_interest": service.run_conflict_interest,
        "pre_tender": service.run_pre_tender,
    }[payload.type]
    return await runner(
        get_db(), org_id, payload.afm, force=payload.force,
    )


@router.post("/sweep")
async def sweep_findings(
    request: Request,
    user: FindingsUser,
    force: bool = Query(default=False),
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    return await service.run_findings_sweep(
        get_db(), org_id, force=force,
    )
