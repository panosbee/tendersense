"""Password reset token repository."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.password_reset import (
    TOKEN_TTL_HOURS,
    PasswordResetRequest,
    generate_reset_token,
)


COLLECTION = "password_resets"


async def create_for_user(
    user_id: ObjectId,
    user_email: str,
    user_company: str | None,
    ip_address: str | None,
) -> PasswordResetRequest:
    db = get_db()
    # Ακύρωσε τυχόν προηγούμενα pending tokens του χρήστη — μόνο 1 ενεργό.
    await db[COLLECTION].update_many(
        {"user_id": user_id, "status": "pending"},
        {"$set": {"status": "expired", "updated_at": utcnow()}},
    )
    token = generate_reset_token()
    doc = PasswordResetRequest(
        user_id=user_id,
        user_email=user_email,
        user_company=user_company,
        token=token,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=TOKEN_TTL_HOURS),
        ip_address=ip_address,
    )
    res = await db[COLLECTION].insert_one(doc.to_mongo())
    doc.id = res.inserted_id
    return doc


async def find_active_by_token(token: str) -> dict[str, Any] | None:
    doc = await get_db()[COLLECTION].find_one({"token": token, "status": "pending"})
    if not doc:
        return None
    exp = doc.get("expires_at")
    if exp and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp and exp < datetime.now(timezone.utc):
        await get_db()[COLLECTION].update_one(
            {"_id": doc["_id"]}, {"$set": {"status": "expired", "updated_at": utcnow()}}
        )
        return None
    return doc


async def mark_used(token_id: ObjectId) -> None:
    await get_db()[COLLECTION].update_one(
        {"_id": token_id},
        {"$set": {"status": "used", "used_at": utcnow(), "updated_at": utcnow()}},
    )


async def list_pending(*, limit: int = 100) -> list[dict[str, Any]]:
    """Lazy expiry όσων έχουν λήξει."""
    db = get_db()
    now = datetime.now(timezone.utc)
    await db[COLLECTION].update_many(
        {"status": "pending", "expires_at": {"$lt": now}},
        {"$set": {"status": "expired", "updated_at": utcnow()}},
    )
    cursor = db[COLLECTION].find({"status": "pending"}).sort("created_at", -1).limit(limit)
    return [d async for d in cursor]


async def count_pending() -> int:
    return await get_db()[COLLECTION].count_documents({"status": "pending"})
