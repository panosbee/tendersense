"""Watchlist repository — items («Ακολουθώ») + feed (κινήσεις) + state.

Collections:
  - watchlist_items: τι ακολουθεί ο χρήστης (soft delete με active=False).
  - watchlist_feed:  οι κινήσεις που εντοπίστηκαν (dedup ανά ref_key).
  - watchlist_state: watermarks ανά πηγή (incremental sweeps).

Μοτίβο: ίδιο με award_repo/deadline_reminders — best-effort, fail-safe.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from backend.core.watchlist.matching import MAX_ITEMS_PER_USER, WatchlistError
from backend.db.mongo import get_db

ITEMS = "watchlist_items"
FEED = "watchlist_feed"
STATE = "watchlist_state"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ser(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    """Serialization για JSON: ObjectId→str, datetimes→iso."""
    if doc is None:
        return None
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if isinstance(v, ObjectId):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        elif isinstance(v, dict):
            out[k] = ser(v)
        elif isinstance(v, list):
            out[k] = [
                ser(x) if isinstance(x, dict)
                else (str(x) if isinstance(x, ObjectId)
                      else (x.isoformat() if isinstance(x, datetime) else x))
                for x in v
            ]
        else:
            out[k] = v
    if "_id" in out and "id" not in out:
        out["id"] = out.pop("_id")
    return out


async def add_item(
    *, user_id: Any, kind: str, key: str, label: str,
) -> tuple[dict[str, Any], bool]:
    """Προσθήκη/επανενεργοποίηση — γυρίζει (item, created).

    Idempotent: ίδιο (user, kind, key) → ίδιο doc. Unique index σε
    επίπεδο DB κρατά την υπόσχεση ακόμη και σε race.
    """
    db = get_db()
    now = _now()
    existing = await db[ITEMS].find_one(
        {"user_id": user_id, "kind": kind, "key": key})
    if existing:
        if not existing.get("active"):
            await db[ITEMS].update_one(
                {"_id": existing["_id"]},
                {"$set": {"active": True, "label": label, "updated_at": now}})
            existing.update({"active": True, "label": label})
        return ser(existing), False

    active_count = await db[ITEMS].count_documents(
        {"user_id": user_id, "active": True})
    if active_count >= MAX_ITEMS_PER_USER:
        raise WatchlistError(
            f"Μέγιστο {MAX_ITEMS_PER_USER} ενεργά items — διέγραψε κάποια")

    doc = {
        "user_id": user_id, "kind": kind, "key": key, "label": label,
        "active": True, "created_at": now, "updated_at": now,
    }
    try:
        res = await db[ITEMS].insert_one(doc)
        doc["_id"] = res.inserted_id
    except DuplicateKeyError:
        # race: το πήρε άλλος request — γύρνα το υπάρχον
        raced = await db[ITEMS].find_one(
            {"user_id": user_id, "kind": kind, "key": key})
        if raced:
            return ser(raced), False
        raise
    return ser(doc), True


async def list_items(user_id: Any) -> list[dict[str, Any]]:
    db = get_db()
    rows = await db[ITEMS].find(
        {"user_id": user_id, "active": True}
    ).sort("created_at", -1).to_list(length=MAX_ITEMS_PER_USER * 2)
    return [ser(d) for d in rows]


async def get_active_item(item_id: str, user_id: Any) -> dict[str, Any] | None:
    if not ObjectId.is_valid(item_id):
        return None
    db = get_db()
    return await db[ITEMS].find_one(
        {"_id": ObjectId(item_id), "user_id": user_id, "active": True})


async def deactivate_item(item_id: str, user_id: Any) -> bool:
    if not ObjectId.is_valid(item_id):
        raise WatchlistError("Άκυρο item id")
    db = get_db()
    res = await db[ITEMS].update_one(
        {"_id": ObjectId(item_id), "user_id": user_id, "active": True},
        {"$set": {"active": False, "updated_at": _now()}})
    return bool(res.modified_count)


async def find_item(user_id: Any, kind: str, key: str) -> dict[str, Any] | None:
    db = get_db()
    return await db[ITEMS].find_one(
        {"user_id": user_id, "kind": kind, "key": key, "active": True})


# ── Feed ─────────────────────────────────────────────────────────────────

async def insert_feed_entry(
    *, user_id: Any, item_id: Any, kind: str, entry: dict[str, Any],
) -> bool:
    """Dedup upsert — γυρίζει True αν ΜΟΛΙΣ δημιουργήθηκε (νέο!)."""
    db = get_db()
    doc = {
        "user_id": user_id, "item_id": item_id, "kind": kind,
        **entry, "read": False, "created_at": _now(),
    }
    res = await db[FEED].update_one(
        {"user_id": user_id, "item_id": item_id,
         "ref_key": entry.get("ref_key")},
        {"$setOnInsert": doc},
        upsert=True)
    return res.upserted_id is not None


async def list_feed(
    user_id: Any, *, limit: int = 50, offset: int = 0,
    unread_only: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    db = get_db()
    q: dict[str, Any] = {"user_id": user_id}
    if unread_only:
        q["read"] = False
    rows = await db[FEED].find(q).sort(
        "created_at", -1).skip(max(0, offset)).limit(
        max(1, min(200, limit))).to_list(length=limit)
    unread = await count_unread(user_id)
    return [ser(d) for d in rows], unread


async def count_unread(user_id: Any) -> int:
    db = get_db()
    return await db[FEED].count_documents({"user_id": user_id, "read": False})


async def mark_read(
    user_id: Any, *, ids: list[str] | None = None, all_: bool = False,
) -> int:
    db = get_db()
    q: dict[str, Any] = {"user_id": user_id, "read": False}
    if not all_:
        oids = [ObjectId(i) for i in (ids or []) if ObjectId.is_valid(i)]
        if not oids:
            return 0
        q["_id"] = {"$in": oids}
    res = await db[FEED].update_many(q, {"$set": {"read": True}})
    return int(res.modified_count)


async def find_active_items_all_users() -> list[dict[str, Any]]:
    """Για τη sweep — όλα τα ενεργά items όλων των χρηστών."""
    db = get_db()
    return await db[ITEMS].find({"active": True}).to_list(length=10000)
