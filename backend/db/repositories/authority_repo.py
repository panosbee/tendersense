"""Authority repository — Mongo persistence for contracting authorities."""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from pymongo import ReturnDocument

from backend.db.mongo import get_db
from backend.models.authority import ContractingAuthority
from backend.models.base import utcnow


COLLECTION = "contracting_authorities"


async def upsert_authority(authority: ContractingAuthority) -> dict[str, Any]:
    db = get_db()
    incoming = authority.to_mongo()
    incoming.pop("_id", None)
    incoming.pop("created_at", None)
    incoming["updated_at"] = utcnow()
    return await db[COLLECTION].find_one_and_update(
        {"official_name": authority.official_name},
        {"$set": incoming, "$setOnInsert": {"created_at": utcnow()}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )


async def list_authorities(
    *,
    active_only: bool = True,
    has_isupplies: bool = False,
    limit: int = 200,
) -> list[dict[str, Any]]:
    q: dict[str, Any] = {}
    if active_only:
        q["active"] = True
    if has_isupplies:
        q["isupplies.enabled"] = True
    cursor = get_db()[COLLECTION].find(q).limit(limit)
    return [d async for d in cursor]


async def get_authority(authority_id: str) -> dict[str, Any] | None:
    if not ObjectId.is_valid(authority_id):
        return None
    return await get_db()[COLLECTION].find_one({"_id": ObjectId(authority_id)})


async def update_isupplies_status(
    authority_id: ObjectId,
    *,
    enabled: bool | None = None,
    last_scrape: bool = False,
    bump_failure: bool = False,
    reset_failures: bool = False,
) -> None:
    set_fields: dict[str, Any] = {"updated_at": utcnow()}
    inc_fields: dict[str, Any] = {}
    if enabled is not None:
        set_fields["isupplies.enabled"] = enabled
    if last_scrape:
        set_fields["isupplies.last_scrape"] = utcnow()
    if reset_failures:
        set_fields["isupplies.failures"] = 0
    if bump_failure:
        inc_fields["isupplies.failures"] = 1
    update: dict[str, Any] = {"$set": set_fields}
    if inc_fields:
        update["$inc"] = inc_fields
    await get_db()[COLLECTION].update_one({"_id": authority_id}, update)
