"""License key repository + helpers."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.license import LicenseKey, generate_key


COLLECTION = "license_keys"


async def create_key(
    *,
    duration_days: int,
    created_by: ObjectId | None,
    plan: str = "starter",
    created_for_email: str | None = None,
    invoice_number: str | None = None,
    amount_eur: float | None = None,
    notes: str | None = None,
) -> LicenseKey:
    db = get_db()
    # Avoid astronomically rare collisions with up to 5 retries
    for _ in range(5):
        candidate = generate_key()
        if not await db[COLLECTION].find_one({"key": candidate}):
            break
    else:
        raise RuntimeError("Could not generate unique license key")

    doc = LicenseKey(
        key=candidate,
        duration_days=duration_days,
        plan=plan,
        created_by=created_by,
        created_for_email=created_for_email,
        invoice_number=invoice_number,
        amount_eur=amount_eur,
        notes=notes,
    )
    res = await db[COLLECTION].insert_one(doc.to_mongo())
    doc.id = res.inserted_id
    return doc


async def find_by_key(key: str) -> dict[str, Any] | None:
    return await get_db()[COLLECTION].find_one({"key": key.strip()})


async def list_keys(*, limit: int = 200) -> list[dict[str, Any]]:
    cursor = get_db()[COLLECTION].find({}).sort("created_at", -1).limit(limit)
    return [doc async for doc in cursor]


async def mark_redeemed(key_id: ObjectId, user_id: ObjectId) -> bool:
    """Atomic claim: επιτυγχάνει ΜΟΝΟ αν το κλειδί ήταν unused.

    Επιστρέφει True αν το πήραμε εμείς, False αν κάποιος άλλος πρόλαβε.
    """
    res = await get_db()[COLLECTION].update_one(
        {"_id": key_id, "status": "unused"},
        {"$set": {
            "status": "redeemed",
            "redeemed_by": user_id,
            "redeemed_at": utcnow(),
            "updated_at": utcnow(),
        }},
    )
    return res.modified_count > 0


async def revoke_key(key_id: ObjectId) -> bool:
    res = await get_db()[COLLECTION].update_one(
        {"_id": key_id, "status": {"$ne": "redeemed"}},
        {"$set": {"status": "revoked", "updated_at": utcnow()}},
    )
    return res.modified_count > 0


def expiry_from_now(days: int) -> datetime:
    """Returns timezone-aware UTC datetime."""
    return datetime.now(timezone.utc) + timedelta(days=days)
