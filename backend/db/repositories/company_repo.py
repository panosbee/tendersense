"""Company profiles repository (ΓΕΜΗ enrichment cache)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from backend.db.mongo import get_db

COLLECTION = "company_profiles"
MISSES = "entity_resolution_misses"
CACHE_TTL_DAYS = 90


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def get_profile(afm: str) -> dict[str, Any] | None:
    doc = await get_db()[COLLECTION].find_one({"afm": afm})
    if not doc:
        return None
    cached = doc.get("cached_at")
    if cached and cached.tzinfo is None:
        cached = cached.replace(tzinfo=timezone.utc)
    if cached and cached < _now() - timedelta(days=CACHE_TTL_DAYS):
        return None  # stale — refetch
    return doc


async def save_profile(profile: dict[str, Any]) -> None:
    db = get_db()
    afm = profile.get("afm")
    if not afm:
        return
    await db[COLLECTION].update_one(
        {"afm": afm},
        {"$set": {**profile, "cached_at": _now()},
         "$setOnInsert": {"created_at": _now()}},
        upsert=True,
    )


async def profiles_for_afms(afms: list[str]) -> dict[str, dict[str, Any]]:
    if not afms:
        return {}
    out: dict[str, dict[str, Any]] = {}
    cursor = get_db()[COLLECTION].find({"afm": {"$in": afms}})
    async for doc in cursor:
        out[doc["afm"]] = doc
    return out


async def mark_miss(afm: str, *, retry_days: int = 30) -> None:
    """Negative cache for GEMI 404s so the same unknown AFMs are not retried daily."""
    if not afm:
        return
    now = _now()
    await get_db()[MISSES].update_one(
        {"afm": afm},
        {"$set": {"afm": afm,
                  "retry_after": now + timedelta(days=retry_days),
                  "updated_at": now}},
        upsert=True,
    )


async def clear_miss(afm: str) -> None:
    if afm:
        await get_db()[MISSES].delete_one({"afm": afm})


async def _misses() -> set[str]:
    now = _now()
    out: set[str] = set()
    async for d in get_db()[MISSES].find(
            {"retry_after": {"$gt": now}}, {"afm": 1}):
        if d.get("afm"):
            out.add(str(d["afm"]))
    return out


async def afms_without_profile(limit: int = 500) -> list[str]:
    """ΑΦΜ αναδόχων ΚΗΜΔΗΣ που δεν έχουν ακόμα ΓΕΜΗ προφίλ."""
    db = get_db()
    known: set[str] = set()
    async for doc in db[COLLECTION].find({}, {"afm": 1}).limit(100000):
        known.add(doc.get("afm"))
    out: list[str] = []
    seen: set[str] = set()
    misses = await _misses()
    async for doc in db.kimdis_contracts.find(
        {"contractors.vat_number": {"$ne": None}}, {"contractors": 1}
    ).limit(10000):
        for c in doc.get("contractors") or []:
            afm = str(c.get("vat_number") or "").strip()
            if (len(afm) == 9 and afm.isdigit() and afm not in known
                    and afm not in seen and afm not in misses):
                seen.add(afm)
                out.append(afm)
                if len(out) >= limit:
                    return out
    return out
