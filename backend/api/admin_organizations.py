"""Admin — Organizations provisioning (Phase 0 InvestSense).

Admin-only. Δημιουργία org, domains (με cache invalidation), status, edition,
members. Νέα paths — μηδέν σύγκρουση με το υπάρχον /api/admin.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.db.repositories import organization_repo as org_repo
from backend.deps import require_admin
from backend.models.organization import (
    CreateOrganizationRequest,
    Edition,
    normalize_domain,
)

router = APIRouter(prefix="/api/admin", tags=["admin-organizations"])

_DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?"
                        r"(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def _serialize_org(doc: dict[str, Any]) -> dict[str, Any]:
    out = dict(doc)
    if out.get("_id") is not None:
        out["id"] = str(out.pop("_id"))
    for key in ("owner_user_id",):
        if out.get(key) is not None:
            out[key] = str(out[key])
    for key in ("created_at", "updated_at"):
        if out.get(key) is not None:
            out[key] = out[key].isoformat()
    return out


def _oid_or_400(org_id: str) -> ObjectId:
    if not ObjectId.is_valid(org_id):
        raise HTTPException(status_code=400, detail="invalid org id")
    return ObjectId(org_id)


class AddDomainRequest(BaseModel):
    domain: str = Field(min_length=4, max_length=253)


class StatusRequest(BaseModel):
    status: Literal["active", "suspended"]


class EditionRequest(BaseModel):
    edition: Edition


class MemberRequest(BaseModel):
    user_id: str = Field(min_length=24, max_length=24)
    role: Literal["owner", "analyst", "viewer", "executive",
                   "commercial", "bid", "technical"] = "viewer"


class ProvisionRequest(BaseModel):
    domain: str = Field(min_length=4, max_length=253)


PROVISION_SCRIPT = "/var/www/tendersense/scripts/provision_org.py"


@router.post("/organizations/{org_id}/provision")
async def provision_domain(org_id: str, payload: ProvisionRequest,
                           _admin=Depends(require_admin)):
    """Στήνει nginx + TLS (certbot) για domain που ΑΝΗΚΕΙ στο org.

    Safety: admin-only + domain membership check + timeout 180s.
    Το script είναι idempotent με rollback (βλ. provision_org.py).
    """
    import asyncio

    oid = _oid_or_400(org_id)
    org = await org_repo.find_by_id(oid)
    if org is None:
        raise HTTPException(status_code=404, detail="Η εγκατάσταση δεν βρέθηκε.")
    domain = normalize_domain(payload.domain)
    if domain not in (org.get("domains") or []):
        raise HTTPException(
            status_code=422,
            detail="Το domain δεν ανήκει σε αυτή την εγκατάσταση.")

    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            "python3", PROVISION_SCRIPT, domain,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
        ok = proc.returncode == 0
    except asyncio.TimeoutError:
        if proc is not None:
            proc.kill()
        return {"ok": False, "output": "timeout (180s)"}
    output = (out_b or b"").decode("utf-8", "replace")
    return {"ok": ok, "output": output[-4000:]}


@router.get("/organizations")
async def list_organizations(_admin=Depends(require_admin)):
    docs = await org_repo.list_orgs()
    return {"organizations": [_serialize_org(d) for d in docs]}


@router.post("/organizations", status_code=status.HTTP_201_CREATED)
async def create_organization(payload: CreateOrganizationRequest,
                              _admin=Depends(require_admin)):
    try:
        # Validation του slug γίνεται από το Organization model.
        existing = await org_repo.find_by_slug(payload.slug)
        if existing:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="Το slug χρησιμοποιείται ήδη.")
        org = await org_repo.create_org(
            slug=payload.slug, name=payload.name,
            edition=payload.edition, domains=payload.domains,
            contact_email=payload.contact_email, notes=payload.notes)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=str(exc)) from None
    return _serialize_org(org.to_mongo())


@router.post("/organizations/{org_id}/domains")
async def add_domain(org_id: str, payload: AddDomainRequest,
                     _admin=Depends(require_admin)):
    domain = normalize_domain(payload.domain)
    if not _DOMAIN_RE.match(domain):
        raise HTTPException(status_code=422, detail="Μη έγκυρο domain.")
    ok = await org_repo.add_domain(_oid_or_400(org_id), domain)
    if not ok:
        raise HTTPException(status_code=404, detail="Η εγκατάσταση δεν βρέθηκε.")
    from backend.core.tenancy import invalidate_host_cache

    invalidate_host_cache()
    return {"ok": True, "domain": domain}


@router.delete("/organizations/{org_id}/domains/{domain}")
async def remove_domain(org_id: str, domain: str,
                        _admin=Depends(require_admin)):
    ok = await org_repo.remove_domain(_oid_or_400(org_id), domain)
    if not ok:
        raise HTTPException(status_code=404, detail="Το domain δεν βρέθηκε.")
    from backend.core.tenancy import invalidate_host_cache

    invalidate_host_cache()
    return {"ok": True}


@router.post("/organizations/{org_id}/status")
async def set_status(org_id: str, payload: StatusRequest,
                     _admin=Depends(require_admin)):
    ok = await org_repo.set_status(_oid_or_400(org_id), payload.status)
    if not ok:
        raise HTTPException(status_code=404, detail="Η εγκατάσταση δεν βρέθηκε.")
    from backend.core.tenancy import invalidate_host_cache

    invalidate_host_cache()
    return {"ok": True}


@router.post("/organizations/{org_id}/edition")
async def set_edition(org_id: str, payload: EditionRequest,
                      _admin=Depends(require_admin)):
    ok = await org_repo.set_edition(_oid_or_400(org_id), payload.edition)
    if not ok:
        raise HTTPException(status_code=404, detail="Η εγκατάσταση δεν βρέθηκε.")
    from backend.core.tenancy import invalidate_host_cache

    invalidate_host_cache()
    return {"ok": True}


@router.get("/organizations/{org_id}/members")
async def list_members(org_id: str, _admin=Depends(require_admin)):
    members = await org_repo.list_members(_oid_or_400(org_id))
    return {"members": [
        {"user_id": str(m["user_id"]), "role": m.get("role", "viewer")}
        for m in members
    ]}


@router.post("/organizations/{org_id}/members")
async def add_member(org_id: str, payload: MemberRequest,
                     _admin=Depends(require_admin)):
    if not ObjectId.is_valid(payload.user_id):
        raise HTTPException(status_code=400, detail="invalid user id")
    try:
        await org_repo.add_member(_oid_or_400(org_id),
                                  ObjectId(payload.user_id), payload.role)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"ok": True}


@router.delete("/organizations/{org_id}/members/{user_id}")
async def remove_member(org_id: str, user_id: str,
                        _admin=Depends(require_admin)):
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=400, detail="invalid user id")
    ok = await org_repo.remove_member(_oid_or_400(org_id), ObjectId(user_id))
    if not ok:
        raise HTTPException(status_code=404, detail="Το μέλος δεν βρέθηκε.")
    return {"ok": True}
