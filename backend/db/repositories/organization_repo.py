"""Organization repository — Phase 0 InvestSense (νέο, δεν αγγίζει υπάρχοντα)."""
from __future__ import annotations

from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.organization import Organization, normalize_domain

COLLECTION = "organizations"


async def create_org(
    *,
    slug: str,
    name: str,
    edition: str = "tender",
    domains: list[str] | None = None,
    owner_user_id: ObjectId | None = None,
    contact_email: str | None = None,
    notes: str | None = None,
) -> Organization:
    org = Organization(
        slug=slug, name=name, edition=edition,  # type: ignore[arg-type]
        domains=domains or [], owner_user_id=owner_user_id,
        contact_email=contact_email, notes=notes,
    )
    res = await get_db()[COLLECTION].insert_one(org.to_mongo())
    org.id = res.inserted_id
    return org


async def find_by_slug(slug: str) -> dict[str, Any] | None:
    return await get_db()[COLLECTION].find_one({"slug": (slug or "").strip().lower()})


async def find_by_id(org_id: ObjectId) -> dict[str, Any] | None:
    return await get_db()[COLLECTION].find_one({"_id": org_id})


async def find_by_domain(domain: str) -> dict[str, Any] | None:
    d = normalize_domain(domain)
    if not d:
        return None
    return await get_db()[COLLECTION].find_one({"domains": d, "status": "active"})


async def list_orgs(*, limit: int = 200) -> list[dict[str, Any]]:
    cursor = get_db()[COLLECTION].find({}).sort("created_at", -1).limit(limit)
    return [doc async for doc in cursor]


async def list_orgs_for_user(user_id: ObjectId) -> list[dict[str, Any]]:
    """Ενεργά org όπου ο χρήστης είναι μέλος (login/host-aware redirect)."""
    cursor = get_db()[COLLECTION_MEMBERS].find({"user_id": user_id})
    orgs: list[dict[str, Any]] = []
    async for mem in cursor:
        org = await find_by_id(mem.get("org_id"))
        if org and org.get("status") == "active":
            orgs.append(org)
    return orgs


async def add_domain(org_id: ObjectId, domain: str) -> bool:
    d = normalize_domain(domain)
    if not d:
        return False
    res = await get_db()[COLLECTION].update_one(
        {"_id": org_id},
        {"$addToSet": {"domains": d}, "$set": {"updated_at": utcnow()}},
    )
    return res.modified_count > 0


async def remove_domain(org_id: ObjectId, domain: str) -> bool:
    d = normalize_domain(domain)
    res = await get_db()[COLLECTION].update_one(
        {"_id": org_id},
        {"$pull": {"domains": d}, "$set": {"updated_at": utcnow()}},
    )
    return res.modified_count > 0


async def set_status(org_id: ObjectId, status: str) -> bool:
    res = await get_db()[COLLECTION].update_one(
        {"_id": org_id},
        {"$set": {"status": status, "updated_at": utcnow()}},
    )
    return res.modified_count > 0


async def set_edition(org_id: ObjectId, edition: str) -> bool:
    res = await get_db()[COLLECTION].update_one(
        {"_id": org_id},
        {"$set": {"edition": edition, "updated_at": utcnow()}},
    )
    return res.modified_count > 0


# ── Members (org_members) ──────────────────────────────────────────────────
COLLECTION_MEMBERS = "org_members"
MEMBER_ROLES = ("owner", "analyst", "viewer",
                "executive", "commercial", "bid", "technical")


async def single_org_id_for_user(user_id: Any) -> ObjectId | None:
    """Return the user's org only when membership is unambiguous.

    Used for tenant-scoped events/webhooks. A multi-org user must pass an
    explicit org context; guessing could deliver private events to the wrong
    tenant, so we return None instead.
    """
    try:
        uid = user_id if isinstance(user_id, ObjectId) else ObjectId(str(user_id))
    except Exception:  # noqa: BLE001
        return None
    cursor = get_db()[COLLECTION_MEMBERS].find({"user_id": uid}).limit(2)
    memberships = [m async for m in cursor]
    if len(memberships) != 1:
        return None
    return memberships[0].get("org_id")


async def add_member(org_id: ObjectId, user_id: ObjectId,
                     role: str = "viewer") -> bool:
    """Upsert μέλους — επιστρέφει πάντα True (idempotent)."""
    if role not in MEMBER_ROLES:
        raise ValueError(f"invalid role: {role!r}")
    await get_db()[COLLECTION_MEMBERS].update_one(
        {"org_id": org_id, "user_id": user_id},
        {"$set": {"role": role, "updated_at": utcnow()},
         "$setOnInsert": {"created_at": utcnow()}},
        upsert=True,
    )
    return True


async def role_for_user(user_id: ObjectId,
                        org_id: ObjectId | None = None) -> str | None:
    """Business role του χρήστη, optionally scoped to one org.

    Without `org_id` this preserves the legacy first-membership behavior for
    platform pages. Callers with a resolved tenant MUST pass `org_id` so a
    multi-org user cannot inherit a role from another tenant.
    """
    q: dict = {"user_id": user_id}
    if org_id is not None:
        q["org_id"] = org_id
    doc = await get_db()[COLLECTION_MEMBERS].find_one(q, {"role": 1})
    return (doc or {}).get("role")


async def is_member(org_id: ObjectId, user_id: ObjectId) -> bool:
    doc = await get_db()[COLLECTION_MEMBERS].find_one(
        {"org_id": org_id, "user_id": user_id})
    return doc is not None


async def list_members(org_id: ObjectId) -> list[dict[str, Any]]:
    cursor = get_db()[COLLECTION_MEMBERS].find({"org_id": org_id})
    return [doc async for doc in cursor]


async def remove_member(org_id: ObjectId, user_id: ObjectId) -> bool:
    res = await get_db()[COLLECTION_MEMBERS].delete_one(
        {"org_id": org_id, "user_id": user_id})
    return res.deleted_count > 0
