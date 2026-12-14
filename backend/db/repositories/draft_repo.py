"""Draft repository — persistence for AI-generated proposal drafts."""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from pymongo import ReturnDocument

from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.draft import Draft

COLLECTION = "drafts"


async def upsert_draft(draft: Draft) -> dict[str, Any]:
    """Upsert by ``match_id`` — re-generation overwrites AI fields, but
    preserves user_edited_content / user_price_eur / user_notes / status."""
    db = get_db()
    incoming = draft.to_mongo()
    incoming.pop("_id", None)
    incoming.pop("created_at", None)

    preserve = {"user_edited_content", "user_price_eur", "user_notes", "status",
                "submitted_at"}
    set_on_insert: dict[str, Any] = {"created_at": utcnow()}
    set_fields: dict[str, Any] = {}
    for k, v in incoming.items():
        if k in preserve:
            set_on_insert.setdefault(k, v)
            continue
        set_fields[k] = v
    set_fields["updated_at"] = utcnow()

    return await db[COLLECTION].find_one_and_update(
        {"match_id": draft.match_id},
        {"$set": set_fields, "$setOnInsert": set_on_insert},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )


async def get_for_user(user_id: ObjectId, draft_id: str) -> dict[str, Any] | None:
    if not ObjectId.is_valid(draft_id):
        return None
    return await get_db()[COLLECTION].find_one(
        {"_id": ObjectId(draft_id), "user_id": user_id}
    )


async def get_by_match(user_id: ObjectId, match_id: ObjectId) -> dict[str, Any] | None:
    return await get_db()[COLLECTION].find_one(
        {"user_id": user_id, "match_id": match_id}
    )


async def list_for_user(
    user_id: ObjectId,
    *,
    status: str | None = None,
    limit: int = 50,
    skip: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    db = get_db()
    q: dict[str, Any] = {"user_id": user_id}
    if status:
        q["status"] = status
    total = await db[COLLECTION].count_documents(q)
    cursor = (
        db[COLLECTION].find(q).sort("updated_at", -1).skip(skip).limit(limit)
    )
    return [d async for d in cursor], total


async def update_user_edits(
    user_id: ObjectId,
    draft_id: str,
    *,
    user_edited_content: dict[str, str] | None = None,
    user_price_eur: float | None = None,
    user_notes: str | None = None,
    status: str | None = None,
    checklist: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    if not ObjectId.is_valid(draft_id):
        return None
    set_fields: dict[str, Any] = {"updated_at": utcnow()}
    if user_edited_content is not None:
        set_fields["user_edited_content"] = user_edited_content
    if user_price_eur is not None:
        set_fields["user_price_eur"] = user_price_eur
    if user_notes is not None:
        set_fields["user_notes"] = user_notes
    if status is not None:
        set_fields["status"] = status
        if status == "submitted":
            set_fields["submitted_at"] = utcnow()
    if checklist is not None:
        set_fields["checklist"] = checklist
    return await get_db()[COLLECTION].find_one_and_update(
        {"_id": ObjectId(draft_id), "user_id": user_id},
        {"$set": set_fields},
        return_document=ReturnDocument.AFTER,
    )


async def delete_draft(user_id: ObjectId, draft_id: str) -> bool:
    if not ObjectId.is_valid(draft_id):
        return False
    res = await get_db()[COLLECTION].delete_one(
        {"_id": ObjectId(draft_id), "user_id": user_id}
    )
    return res.deleted_count > 0
