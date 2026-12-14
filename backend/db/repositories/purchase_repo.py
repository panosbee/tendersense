"""Purchase request repository."""
from __future__ import annotations

from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.purchase import PurchaseRequest


COLLECTION = "purchase_requests"


async def create(req: PurchaseRequest) -> PurchaseRequest:
    res = await get_db()[COLLECTION].insert_one(req.to_mongo())
    req.id = res.inserted_id
    return req


async def find(req_id: ObjectId) -> dict[str, Any] | None:
    return await get_db()[COLLECTION].find_one({"_id": req_id})


async def list_all(*, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    q: dict[str, Any] = {}
    if status:
        q["status"] = status
    cursor = get_db()[COLLECTION].find(q).sort("created_at", -1).limit(limit)
    return [d async for d in cursor]


async def list_for_user(user_id: ObjectId, *, limit: int = 50) -> list[dict[str, Any]]:
    cursor = get_db()[COLLECTION].find({"user_id": user_id}).sort("created_at", -1).limit(limit)
    return [d async for d in cursor]


async def mark_fulfilled(
    req_id: ObjectId,
    *,
    key_id: ObjectId,
    key_str: str,
    invoice_number: str | None,
    admin_notes: str | None,
) -> None:
    await get_db()[COLLECTION].update_one(
        {"_id": req_id},
        {"$set": {
            "status": "fulfilled",
            "issued_key_id": key_id,
            "issued_key": key_str,
            "invoice_number": invoice_number,
            "admin_notes": admin_notes,
            "updated_at": utcnow(),
        }},
    )


async def cancel(req_id: ObjectId) -> bool:
    res = await get_db()[COLLECTION].update_one(
        {"_id": req_id, "status": "pending"},
        {"$set": {"status": "cancelled", "updated_at": utcnow()}},
    )
    return res.modified_count > 0


async def count_pending() -> int:
    return await get_db()[COLLECTION].count_documents({"status": "pending"})
