"""API Keys — Φάση Δ, Δ1. Η πόρτα για εξωτερικά συστήματα & τρίτους.

Τα /api/v1 endpoints σήμερα θέλουν bearer token χρήστη. Τα API keys
επιτρέπουν σε εξωτερικά συστήματα (DMS/ERP/integrations) να μιλάνε στο
Public API με δικά τους διαπιστευτήρια — χωρίς user session.

Ασφάλεια:
- ΜΟΝΟ hash αποθηκεύεται (sha256) — το καθαρό κλειδί εμφανίζεται ΜΙΑ
  φορά, κατά τη δημιουργία.
- scopes: read:events, read:projects, write:feedback — ελάχιστο προνόμιο.
- revocation: soft — το κλειδί απενεργοποιείται, ποτέ δεν διαγράφεται.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone
from typing import Any

from backend.db.mongo import get_db

COLLECTION = "api_keys"

VALID_SCOPES = {"read:events", "read:projects", "write:feedback",
                "write:actions"}
MAX_KEYS_PER_USER = 10


class ApiKeyError(ValueError):
    pass


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def generate_key() -> str:
    return "ts_" + secrets.token_hex(24)


async def create_api_key(
    *,
    user_id: Any,
    name: str,
    scopes: list[str],
) -> dict[str, Any]:
    name = (name or "").strip()[:120]
    if not name:
        raise ApiKeyError("Το όνομα είναι υποχρεωτικό")
    scopes = [s for s in scopes if s in VALID_SCOPES]
    if not scopes:
        raise ApiKeyError("Δεν δόθηκαν έγκυρα scopes")
    db = get_db()
    count = await db[COLLECTION].count_documents({"user_id": user_id, "active": True})
    if count >= MAX_KEYS_PER_USER:
        raise ApiKeyError(f"Μέγιστο {MAX_KEYS_PER_USER} κλειδιά ανά χρήστη")
    secret = generate_key()
    doc = {
        "user_id": user_id,
        "name": name,
        "key_hash": _hash(secret),
        "key_prefix": secret[:8],
        "scopes": sorted(set(scopes)),
        "active": True,
        "created_at": datetime.now(timezone.utc),
        "last_used_at": None,
        "revoked_at": None,
    }
    res = await db[COLLECTION].insert_one(doc)
    out = {k: v for k, v in doc.items() if k not in ("key_hash", "_id")}
    out["user_id"] = str(user_id)  # ObjectId → str (FastAPI serialization)
    out["id"] = str(res.inserted_id)
    out["secret"] = secret  # ΜΟΝΗ φορά που επιστρέφεται καθαρό
    return out


async def validate_api_key(secret: str, scope: str) -> dict[str, Any] | None:
    """Επικυρώνει API key + scope — επιστρέφει το doc αν έγκυρο."""
    if not secret or not secret.startswith("ts_"):
        return None
    db = get_db()
    doc = await db[COLLECTION].find_one({"key_hash": _hash(secret), "active": True})
    if not doc:
        return None
    if scope not in (doc.get("scopes") or []):
        return None
    await db[COLLECTION].update_one(
        {"_id": doc["_id"]},
        {"$set": {"last_used_at": datetime.now(timezone.utc)}})
    return doc


async def list_api_keys(user_id: Any) -> list[dict[str, Any]]:
    db = get_db()
    cursor = db[COLLECTION].find({"user_id": user_id, "active": True})
    out = []
    async for d in cursor:
        item = {k: v for k, v in d.items() if k not in ("key_hash", "_id")}
        item["id"] = str(d.get("_id"))
        item["user_id"] = str(d.get("user_id"))
        if isinstance(item.get("created_at"), datetime):
            item["created_at"] = item["created_at"].isoformat()
        if isinstance(item.get("last_used_at"), datetime):
            item["last_used_at"] = item["last_used_at"].isoformat()
        out.append(item)
    return out


async def revoke_api_key(key_id: str, user_id: Any) -> bool:
    from bson import ObjectId

    if not ObjectId.is_valid(key_id):
        raise ApiKeyError("Άκυρο key id")
    db = get_db()
    r = await db[COLLECTION].update_one(
        {"_id": ObjectId(key_id), "user_id": user_id, "active": True},
        {"$set": {"active": False, "revoked_at": datetime.now(timezone.utc)}})
    return bool(r.modified_count)
