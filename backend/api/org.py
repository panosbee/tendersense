from __future__ import annotations

from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.core.agent.tenants import bid_role_for_org
from backend.db.mongo import get_db
from backend.db.repositories import organization_repo
from backend.deps import current_org, require_supplier
from backend.models.user import User

router = APIRouter(prefix="/api/org", tags=["org"])

ROLES = set(organization_repo.MEMBER_ROLES)


class MemberPayload(BaseModel):
    email: str
    role: str = "viewer"


class RolePayload(BaseModel):
    role: str


def _org(org: dict | None) -> dict:
    if not org:
        raise HTTPException(status_code=404, detail="Δεν υπάρχει org context.")
    return org


async def _require_owner(user: User, org: dict) -> None:
    role = await bid_role_for_org(user, org)
    if (role == "owner" or str(org.get("owner_user_id")) == str(user.id)
            or getattr(user, "is_admin", False)):
        return
    raise HTTPException(status_code=403, detail="Απαιτείται org owner.")


async def _member_rows(org_id: ObjectId) -> list[dict[str, Any]]:
    db = get_db()
    rows = await organization_repo.list_members(org_id)
    out = []
    for row in rows:
        member = await db["users"].find_one(
            {"_id": row.get("user_id")},
            {"email": 1, "company_name": 1, "role": 1})
        out.append({
            "user_id": str(row.get("user_id")),
            "role": row.get("role"),
            "email": (member or {}).get("email") or "",
            "name": (member or {}).get("company_name") or "",
        })
    return out


@router.get("/members")
async def list_members(user: User = Depends(require_supplier),
                       org: dict | None = Depends(current_org)) -> dict:
    org = _org(org)
    rows = await _member_rows(org["_id"])
    for row in rows:
        row["is_self"] = row["user_id"] == str(user.id)
    return {"org": {"id": str(org["_id"]), "name": org.get("name")},
            "members": rows, "roles": sorted(ROLES)}


@router.post("/members", status_code=201)
async def add_member(payload: MemberPayload,
                     user: User = Depends(require_supplier),
                     org: dict | None = Depends(current_org)) -> dict:
    org = _org(org)
    await _require_owner(user, org)
    if payload.role not in ROLES:
        raise HTTPException(status_code=400, detail="Μη έγκυρος ρόλος.")
    db = get_db()
    target = await db["users"].find_one({"email": payload.email.strip().lower()}, {"_id": 1})
    if not target:
        raise HTTPException(status_code=404, detail="Δεν βρέθηκε χρήστης με αυτό το email.")
    await organization_repo.add_member(org["_id"], target["_id"], payload.role)
    return {"ok": True, "user_id": str(target["_id"]), "role": payload.role}


@router.patch("/members/{user_id}")
async def set_member_role(user_id: str, payload: RolePayload,
                          user: User = Depends(require_supplier),
                          org: dict | None = Depends(current_org)) -> dict:
    org = _org(org)
    await _require_owner(user, org)
    if payload.role not in ROLES:
        raise HTTPException(status_code=400, detail="Μη έγκριτος ρόλος.")
    try:
        target = ObjectId(user_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Μη έγκυρο user id.") from exc
    await organization_repo.add_member(org["_id"], target, payload.role)
    return {"ok": True, "user_id": user_id, "role": payload.role}


@router.delete("/members/{user_id}")
async def remove_member(user_id: str,
                        user: User = Depends(require_supplier),
                        org: dict | None = Depends(current_org)) -> dict:
    org = _org(org)
    await _require_owner(user, org)
    try:
        target = ObjectId(user_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Μη έγκυρο user id.") from exc
    if target == user.id:
        raise HTTPException(status_code=400, detail="Δεν μπορείς να αφαιρέσεις τον εαυτό σου.")
    if target == org.get("owner_user_id"):
        raise HTTPException(status_code=400, detail="Δεν μπορείς να αφαιρέσεις τον org owner.")
    ok = await organization_repo.remove_member(org["_id"], target)
    if not ok:
        raise HTTPException(status_code=404, detail="Το μέλος δεν βρέθηκε.")
    return {"ok": True}
