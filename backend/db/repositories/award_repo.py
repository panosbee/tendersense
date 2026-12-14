"""Award repository — caches Διαύγεια decisions to reduce API hits.

Two collections:
  - `awards` — denormalized award decisions (one doc per ADA)
  - `award_searches` — cached search results keyed by (query, org_id, page) with TTL

Both are best-effort caches; data is also re-fetchable on demand.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any

from pymongo import ASCENDING, DESCENDING

from backend.db.mongo import get_db
from backend.models.base import utcnow


SEARCH_TTL = timedelta(hours=24)


def _search_key(query: str, organization_id: str | None, page: int, size: int, award_only: bool) -> str:
    raw = f"{(query or '').strip().lower()}|{organization_id or ''}|p{page}|s{size}|a{int(award_only)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


async def get_cached_search(
    query: str, organization_id: str | None, page: int, size: int, award_only: bool
) -> dict[str, Any] | None:
    db = get_db()
    key = _search_key(query, organization_id, page, size, award_only)
    doc = await db.award_searches.find_one({"_id": key})
    if not doc:
        return None
    if doc.get("expires_at") and doc["expires_at"] < utcnow():
        return None
    return doc.get("payload")


async def set_cached_search(
    query: str,
    organization_id: str | None,
    page: int,
    size: int,
    award_only: bool,
    payload: dict[str, Any],
) -> None:
    db = get_db()
    key = _search_key(query, organization_id, page, size, award_only)
    now = utcnow()
    await db.award_searches.update_one(
        {"_id": key},
        {
            "$set": {
                "query": query,
                "organization_id": organization_id,
                "page": page,
                "size": size,
                "award_only": award_only,
                "payload": payload,
                "cached_at": now,
                "expires_at": now + SEARCH_TTL,
            }
        },
        upsert=True,
    )


async def upsert_decisions(decisions: list[dict[str, Any]]) -> int:
    """Persist normalized decisions in awards collection. Returns count upserted."""
    if not decisions:
        return 0
    db = get_db()
    n = 0
    now = utcnow()
    for d in decisions:
        ada = d.get("ada")
        if not ada:
            continue
        await db.awards.update_one(
            {"_id": ada},
            {
                "$set": {**d, "_id": ada, "updated_at": now},
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )
        n += 1
    return n


async def find_by_organization(
    organization_id: str, *, limit: int = 50
) -> list[dict[str, Any]]:
    db = get_db()
    cursor = (
        db.awards.find({"organization_id": organization_id})
        .sort("issue_date", DESCENDING)
        .limit(limit)
    )
    return [d async for d in cursor]


async def find_by_contractor(name: str, *, limit: int = 50) -> list[dict[str, Any]]:
    db = get_db()
    cursor = (
        db.awards.find({"contractor_name": {"$regex": name, "$options": "i"}})
        .sort("issue_date", DESCENDING)
        .limit(limit)
    )
    return [d async for d in cursor]


async def ensure_award_indexes() -> None:
    db = get_db()
    await db.awards.create_index("organization_id")
    await db.awards.create_index("contractor_name")
    await db.awards.create_index([("issue_date", DESCENDING)])
    await db.awards.create_index([("amount_eur", DESCENDING)])
    # TTL on search cache — expire automatically
    await db.award_searches.create_index("expires_at", expireAfterSeconds=0)
