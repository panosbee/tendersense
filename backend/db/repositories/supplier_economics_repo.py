"""supplier_economics — τα οικονομικά του προμηθευτή (user-input).

Ο κανόνας: περιθώρια/κόστη ΔΕΝ εφευρίσκονται. Εισάγονται από τον χρήστη.
Ό,τι λείπει παίρνει default ΜΟΝΟ με ρητή σήμανση «δεν έχει οριστεί».
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db

COLLECTION = "supplier_economics"

FIELD_DEFAULTS: dict[str, float] = {
    "margin_pct": 10.0,
    "bid_cost_pct": 2.0,
    "financing_rate_pct": 8.0,
    "execution_risk_pct": 2.0,
}

EDITABLE_FIELDS = set(FIELD_DEFAULTS)


async def ensure_indexes() -> None:
    await get_db()[COLLECTION].create_index([("user_id", 1)], unique=True)


async def get_economics(user_id: ObjectId) -> dict[str, Any]:
    """Επιστρέφει τα οικονομικά με ρητά set flags ανά πεδίο."""
    doc = await get_db()[COLLECTION].find_one({"user_id": user_id})
    out: dict[str, Any] = {"user_id_set_fields": []}
    for key, default in FIELD_DEFAULTS.items():
        value = None
        user_set = False
        if doc and doc.get(key) is not None:
            value = doc[key]
            user_set = True
            out["user_id_set_fields"].append(key)
        out[key] = value if user_set else default
        out[f"{key}_user_set"] = user_set
    return out


async def upsert_economics(user_id: ObjectId, fields: dict[str, Any]) -> dict[str, Any]:
    """Δέχεται ΜΟΝΟ τα editable πεδία, σαν float. Επιστρέφει το τρέχον state."""
    clean: dict[str, float] = {}
    for key, raw in fields.items():
        if key not in EDITABLE_FIELDS or raw is None:
            continue
        try:
            clean[key] = max(0.0, float(raw))
        except (TypeError, ValueError):
            continue
    if clean:
        await get_db()[COLLECTION].update_one(
            {"user_id": user_id},
            {"$set": {**clean, "updated_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
    return await get_economics(user_id)
