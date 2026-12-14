"""Audited admin impersonation — short-lived, explicit, revocable.

Ένας admin ΔΕΝ βλέπει tenant δεδομένα by default. Για support μπορεί να
ζητήσει impersonation ενός υπαρκτού (μη-admin) χρήστη με αιτιολογία. Το
token ζει 15', έχει claims `imp`/`imp_id`, και κάθε χρήση επαληθεύεται
από το audit record. Ο χρήστης μπορεί να ακυρώσει/λήξει· ο admin δεν
μπορεί να αλλάξει password του στόχου μέσω impersonation.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from bson import ObjectId
from pymongo import DESCENDING

from backend.security import create_access_token

COLLECTION = "admin_impersonations"
TTL_MINUTES = 15
_INDEXED = False


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_indexes(db: Any) -> None:
    global _INDEXED
    if _INDEXED:
        return
    coll = db[COLLECTION]
    await coll.create_index([("imp_id", 1)], unique=True)
    await coll.create_index([("admin_id", 1), ("created_at", DESCENDING)])
    await coll.create_index([("target_user_id", 1), ("created_at", DESCENDING)])
    await coll.create_index([("expires_at", 1)])
    _INDEXED = True


async def create(
    db: Any,
    *,
    admin_id: ObjectId,
    target: dict[str, Any],
    reason: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    await ensure_indexes(db)
    imp_id = uuid4().hex
    now = _now()
    token, ttl = create_access_token(
        subject=str(target["_id"]),
        token_version=int(target.get("token_version") or 0),
        extra={"imp": str(admin_id), "imp_id": imp_id},
        ttl_minutes=TTL_MINUTES,
    )
    doc = {
        "imp_id": imp_id,
        "admin_id": admin_id,
        "target_user_id": target["_id"],
        "target_email": target.get("email"),
        "reason": str(reason)[:500],
        "created_at": now,
        "expires_at": now + timedelta(minutes=TTL_MINUTES),
        "revoked": False,
        "first_used_at": None,
        "ip": ip,
        "user_agent": (user_agent or "")[:300],
    }
    res = await db[COLLECTION].insert_one(doc)
    target_host = None
    try:
        from backend.db.repositories import organization_repo

        orgs = await organization_repo.list_orgs_for_user(target["_id"])
        org = next((o for o in orgs if o.get("edition") == "advisor"),
                   orgs[0] if orgs else None)
        if org:
            doms = [d for d in (org.get("domains") or []) if d]
            if not doms and org.get("domain"):
                doms = [org["domain"]]
            target_host = doms[0] if doms else None
    except Exception:  # noqa: BLE001
        pass
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": ttl,
        "audit_id": str(res.inserted_id),
        "imp_id": imp_id,
        "target": {
            "id": str(target["_id"]),
            "email": target.get("email"),
            "company_name": target.get("company_name"),
            "host": target_host,
        },
        "reason": doc["reason"],
        "note": ("Χρησιμοποίησε το token ως Bearer στον target host. "
                 "Λήγει σε 15' και κάθε χρήση είναι audited."),
    }


async def verify(
    db: Any, imp_id: str, target_user_id: ObjectId,
) -> dict[str, Any] | None:
    if not imp_id:
        return None
    doc = await db[COLLECTION].find_one(
        {"imp_id": imp_id, "revoked": False})
    if not doc:
        return None
    exp = doc.get("expires_at")
    if exp is not None:
        if getattr(exp, "tzinfo", None) is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp <= _now():
            return None
    if str(doc.get("target_user_id")) != str(target_user_id):
        return None
    if not doc.get("first_used_at"):
        try:
            await db[COLLECTION].update_one(
                {"_id": doc["_id"]},
                {"$set": {"first_used_at": _now()}},
            )
        except Exception:  # noqa: BLE001
            pass
    return doc


async def revoke(db: Any, imp_id: str, admin_id: ObjectId) -> bool:
    res = await db[COLLECTION].update_one(
        {"imp_id": imp_id, "admin_id": admin_id, "revoked": False},
        {"$set": {"revoked": True, "revoked_at": _now()}},
    )
    return bool(res.modified_count)


async def list_recent(db: Any, *, limit: int = 50) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = db[COLLECTION].find({}).sort("created_at", DESCENDING).limit(
        max(1, min(200, limit)))
    async for d in cursor:
        out.append({
            "audit_id": str(d["_id"]),
            "imp_id": d.get("imp_id"),
            "admin_id": str(d.get("admin_id")),
            "target_user_id": str(d.get("target_user_id")),
            "target_email": d.get("target_email"),
            "reason": d.get("reason"),
            "created_at": (d.get("created_at").isoformat()
                           if d.get("created_at") else None),
            "expires_at": (d.get("expires_at").isoformat()
                           if d.get("expires_at") else None),
            "first_used_at": (d.get("first_used_at").isoformat()
                              if d.get("first_used_at") else None),
            "revoked": bool(d.get("revoked")),
        })
    return out
