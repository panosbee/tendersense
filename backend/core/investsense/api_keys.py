"""🔑 Public API — API keys & credits (org-scoped, production).

X-API-Key → hash (SHA-256, το raw key ΔΕΝ αποθηκεύεται ποτέ!) → org →
credits (atomic $inc με gate). Χωρίς credits → 402. Fail-closed.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

KEYS_COLLECTION = "api_keys"
CREDITS_COLLECTION = "org_api_credits"
STARTER_CREDITS = 5000
KEY_PREFIX = "ts_"


def _hash(raw: str) -> str:
    return hashlib.sha256(str(raw).encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def create_key(db: Any, org_id: Any, *,
                     name: str = "default") -> dict[str, Any]:
    """Νέο key — το raw εμφανίζεται ΜΙΑ φορά (δεν αποθηκεύεται!)."""
    raw = KEY_PREFIX + secrets.token_urlsafe(32)
    prefix = raw[:11]
    now = _now()
    await db[KEYS_COLLECTION].insert_one({
        "org_id": org_id, "key_hash": _hash(raw), "prefix": prefix,
        "name": str(name or "default")[:60], "active": True,
        "created_at": now, "last_used_at": None,
    })
    await db[CREDITS_COLLECTION].update_one(
        {"org_id": org_id},
        {"$setOnInsert": {"balance": STARTER_CREDITS, "created_at": now}},
        upsert=True)
    cr = await db[CREDITS_COLLECTION].find_one({"org_id": org_id})
    return {"key": raw, "prefix": prefix, "name": name,
            "credits": (cr or {}).get("balance")}


async def list_keys(db: Any, org_id: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    async for k in db[KEYS_COLLECTION].find(
            {"org_id": org_id},
            {"_id": 0, "key_hash": 0, "org_id": 0}).sort("created_at", -1):
        for f in ("created_at", "last_used_at"):
            if isinstance(k.get(f), datetime):
                k[f] = k[f].isoformat()
        out.append(k)
    return out


async def revoke_key(db: Any, org_id: Any, prefix: str) -> bool:
    res = await db[KEYS_COLLECTION].update_one(
        {"org_id": org_id, "prefix": prefix, "active": True},
        {"$set": {"active": False, "revoked_at": _now()}})
    return bool(res.modified_count)


async def peek_key(db: Any, raw: str) -> dict[str, Any] | None:
    """Έλεγχος key χωρίς χρέωση (π.χ. /user endpoint)."""
    if not raw:
        return None
    k = await db[KEYS_COLLECTION].find_one(
        {"key_hash": _hash(raw), "active": True})
    if not k:
        return None
    cr = await db[CREDITS_COLLECTION].find_one({"org_id": k["org_id"]})
    return {"key": k, "credits": int((cr or {}).get("balance") or 0)}


async def spend(db: Any, raw: str) -> dict[str, Any]:
    """Verify + αφαίρεση 1 credit (atomic — μηδέν race!)."""
    k = await peek_key(db, raw)
    if not k:
        return {"ok": False, "error": "invalid_key"}
    upd = await db[CREDITS_COLLECTION].find_one_and_update(
        {"org_id": k["key"]["org_id"], "balance": {"$gt": 0}},
        {"$inc": {"balance": -1}, "$set": {"updated_at": _now()}},
        return_document=True)
    if not upd:
        return {"ok": False, "error": "no_credits",
                "credits": 0, "prefix": k["key"].get("prefix")}
    try:
        await db[KEYS_COLLECTION].update_one(
            {"_id": k["key"]["_id"]},
            {"$set": {"last_used_at": _now()}})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "credits": int(upd.get("balance") or 0),
            "prefix": k["key"].get("prefix"),
            "org_id": k["key"]["org_id"]}


async def top_up(db: Any, org_id: Any, amount: int) -> int:
    """Προσθήκη credits (admin/advisor). Επιστρέφει νέο balance."""
    amount = max(1, min(int(amount), 1_000_000))
    doc = await db[CREDITS_COLLECTION].find_one_and_update(
        {"org_id": org_id},
        {"$inc": {"balance": amount}, "$set": {"updated_at": _now()}},
        upsert=True, return_document=True)
    return int((doc or {}).get("balance") or 0)
