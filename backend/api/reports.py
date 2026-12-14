"""CPV category reports — unified cases + one-click Word download."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.core.reports import service
from backend.core.reports.docx import build_category_docx
from backend.db.mongo import get_db
from backend.deps import require_feature
from backend.models.user import User

router = APIRouter(prefix="/api/reports", tags=["reports"])

ReportsUser = Annotated[User, Depends(require_feature("cpv_reports"))]


class ProfileIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    cpv_prefixes: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    min_value_eur: float = Field(default=100000, ge=0)
    recent_days: int = Field(default=30, ge=1, le=365)
    include_tenders: bool = True
    include_ted: bool = True
    include_calls: bool = False
    include_deliberations: bool = True
    include_expired: bool = False


class ProfilePatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    cpv_prefixes: list[str] | None = None
    keywords: list[str] | None = None
    min_value_eur: float | None = Field(default=None, ge=0)
    recent_days: int | None = Field(default=None, ge=1, le=365)
    include_tenders: bool | None = None
    include_ted: bool | None = None
    include_calls: bool | None = None
    include_deliberations: bool | None = None
    include_expired: bool | None = None
    active: bool | None = None


async def _org_id(request: Request, user: User) -> ObjectId:
    from backend.db.repositories import organization_repo
    from backend.deps import current_org

    try:
        org = await current_org(request)
        if org is not None and await organization_repo.is_member(
                org["_id"], user.id):
            return org["_id"]
    except Exception:
        pass
    orgs = await organization_repo.list_orgs_for_user(user.id)
    if orgs:
        return orgs[0]["_id"]
    raise HTTPException(400, "Δεν βρέθηκε οργανισμός για τα reports.")


@router.get("/profiles")
async def list_profiles(
    request: Request,
    user: ReportsUser,
    counts: bool = False,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    items = await service.list_profiles(get_db(), org_id)
    if counts:
        for item in items:
            report = await service.preview(get_db(), org_id, item["id"])
            if report:
                item["counts"] = report.get("counts") or {}
    return {"items": items, "count": len(items)}


@router.post("/profiles")
async def create_profile(
    payload: ProfileIn,
    request: Request,
    user: ReportsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    try:
        return await service.create_profile(
            get_db(), org_id, payload.model_dump(), created_by=user.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.patch("/profiles/{profile_id}")
async def update_profile(
    profile_id: str,
    payload: ProfilePatch,
    request: Request,
    user: ReportsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    try:
        item = await service.update_profile(
            get_db(), org_id, profile_id,
            {k: v for k, v in payload.model_dump().items()
             if v is not None})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if item is None:
        raise HTTPException(404, "Η κατηγορία δεν βρέθηκε.")
    return item


@router.delete("/profiles/{profile_id}")
async def delete_profile(
    profile_id: str,
    request: Request,
    user: ReportsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    if not await service.delete_profile(get_db(), org_id, profile_id):
        raise HTTPException(404, "Η κατηγορία δεν βρέθηκε.")
    return {"ok": True}


@router.get("/profiles/{profile_id}/preview")
async def preview_profile(
    profile_id: str,
    request: Request,
    user: ReportsUser,
) -> dict[str, Any]:
    org_id = await _org_id(request, user)
    report = await service.preview(get_db(), org_id, profile_id)
    if report is None:
        raise HTTPException(404, "Η κατηγορία δεν βρέθηκε.")
    return report


@router.get("/profiles/{profile_id}/docx")
async def download_profile_docx(
    profile_id: str,
    request: Request,
    user: ReportsUser,
    kind: str = Query("tenders",
                      pattern="^(tenders|deliberations|ted)$"),
) -> StreamingResponse:
    org_id = await _org_id(request, user)
    report = await service.preview(get_db(), org_id, profile_id)
    if report is None:
        raise HTTPException(404, "Η κατηγορία δεν βρέθηκε.")
    data = build_category_docx(report, kind)
    profile = report.get("profile") or {}
    slug = "".join(
        ch if (ch.isascii() and ch.isalnum()) else "_"
        for ch in str(profile.get("name") or "category")
    ).strip("_")[:50] or "category"
    filename = (
        f"tendersense_{slug}_{kind}_"
        + datetime.now(timezone.utc).strftime("%Y%m%d") + ".docx")
    return StreamingResponse(
        iter([data]),
        media_type=("application/vnd.openxmlformats-officedocument."
                    "wordprocessingml.document"),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
