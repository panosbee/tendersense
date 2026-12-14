"""Persistence, query and review service for link hypotheses."""

from __future__ import annotations

from typing import Any

from bson import ObjectId

from backend.core.investsense.link_hypotheses.finders.authority_rotation import (
    run_authority_rotation as _run_authority_rotation,
)
from backend.core.investsense.link_hypotheses.finders.new_entity_old_network import (
    run_new_entity_old_network as _run_new_entity_old_network,
)
from backend.core.investsense.link_hypotheses.finders.shared_ownership import (
    run_shared_ownership as _run_shared_ownership,
)
from backend.core.investsense.link_hypotheses.models import (
    COLLECTION,
    HYPOTHESIS_TYPES,
    STATUSES,
    now_utc,
    serialize_hypothesis,
)


def _oid(value: str | ObjectId) -> ObjectId:
    if isinstance(value, ObjectId):
        return value
    if not ObjectId.is_valid(str(value or "")):
        raise ValueError("invalid hypothesis id")
    return ObjectId(str(value))


async def list_hypotheses(
    db: Any, org_id: ObjectId, *,
    status: str | None = None,
    hypothesis_type: str | None = None,
    limit: int = 30,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"org_id": org_id}
    if status:
        if status not in STATUSES:
            raise ValueError("invalid status")
        query["status"] = status
    else:
        query["status"] = {"$in": ["proposed", "needs_review", "verified"]}
    if hypothesis_type:
        if hypothesis_type not in HYPOTHESIS_TYPES:
            raise ValueError("invalid hypothesis type")
        query["type"] = hypothesis_type
    docs = await (
        db[COLLECTION].find(query)
        .sort([("status", 1), ("confidence", -1), ("created_at", -1)])
        .limit(max(1, min(100, int(limit))))
        .to_list(max(1, min(100, int(limit))))
    )
    return [serialize_hypothesis(d) for d in docs]


async def get_hypothesis(
    db: Any, org_id: ObjectId, hypothesis_id: str,
) -> dict[str, Any] | None:
    doc = await db[COLLECTION].find_one({
        "_id": _oid(hypothesis_id), "org_id": org_id,
    })
    return serialize_hypothesis(doc)


async def review_hypothesis(
    db: Any, org_id: ObjectId, hypothesis_id: str, *,
    decision: str, note: str = "", reviewer_id: ObjectId | None = None,
) -> dict[str, Any] | None:
    if decision not in ("accept", "reject"):
        raise ValueError("decision must be accept or reject")
    status = "verified" if decision == "accept" else "rejected"
    now = now_utc()
    result = await db[COLLECTION].update_one(
        {"_id": _oid(hypothesis_id), "org_id": org_id},
        {"$set": {
            "status": status,
            "review_note": str(note or "")[:1000],
            "reviewed_by": reviewer_id,
            "reviewed_at": now,
            "updated_at": now,
        }},
    )
    if not result.matched_count:
        return None
    return await get_hypothesis(db, org_id, hypothesis_id)


async def summary(db: Any, org_id: ObjectId) -> dict[str, Any]:
    rows = await db[COLLECTION].aggregate([
        {"$match": {"org_id": org_id}},
        {"$group": {"_id": {"status": "$status", "type": "$type"},
                    "n": {"$sum": 1}}},
    ]).to_list(100)
    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    total = 0
    for row in rows:
        key = row.get("_id") or {}
        n = int(row.get("n") or 0)
        total += n
        if key.get("status"):
            by_status[key["status"]] = by_status.get(key["status"], 0) + n
        if key.get("type"):
            by_type[key["type"]] = by_type.get(key["type"], 0) + n
    return {"total": total, "by_status": by_status, "by_type": by_type}


async def run_new_entity_old_network(
    db: Any, org_id: ObjectId, afm: str, *, force: bool = False,
) -> dict[str, Any]:
    return await _run_new_entity_old_network(
        db, org_id, afm, force=force)


async def run_shared_ownership(
    db: Any, org_id: ObjectId, afm: str, *, force: bool = False,
) -> dict[str, Any]:
    return await _run_shared_ownership(
        db, org_id, afm, force=force)


async def run_authority_rotation(
    db: Any, org_id: ObjectId, afm: str, *, force: bool = False,
) -> dict[str, Any]:
    return await _run_authority_rotation(
        db, org_id, afm, force=force)
