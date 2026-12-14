"""Catalog profile repository — single doc per user_id."""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from pymongo import ASCENDING

from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.catalog_profile import CatalogProfile

COLLECTION = "catalog_profiles"

_INDEXES_READY = False


async def ensure_indexes() -> None:
    global _INDEXES_READY
    if _INDEXES_READY:
        return
    db = get_db()
    coll = db[COLLECTION]
    await coll.create_index([("user_id", ASCENDING)], unique=True, name="user_id_unique")
    await coll.create_index([("primary_label", ASCENDING)])
    _INDEXES_READY = True


async def get_profile(user_id: ObjectId) -> CatalogProfile | None:
    await ensure_indexes()
    doc = await get_db()[COLLECTION].find_one({"user_id": user_id})
    if not doc:
        return None
    return CatalogProfile(**doc)


async def upsert_profile(profile: CatalogProfile) -> CatalogProfile:
    await ensure_indexes()
    db = get_db()
    profile.updated_at = utcnow()
    data = profile.to_mongo()
    created_at = data.pop("created_at", profile.created_at)
    data.pop("_id", None)
    await db[COLLECTION].update_one(
        {"user_id": profile.user_id},
        {"$set": data, "$setOnInsert": {"created_at": created_at}},
        upsert=True,
    )
    refreshed = await db[COLLECTION].find_one({"user_id": profile.user_id})
    return CatalogProfile(**refreshed) if refreshed else profile


async def delete_profile(user_id: ObjectId) -> int:
    await ensure_indexes()
    res = await get_db()[COLLECTION].delete_one({"user_id": user_id})
    return int(res.deleted_count or 0)
