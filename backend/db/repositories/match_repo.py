"""Match repository — persist tender↔product matches."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from bson import ObjectId
from pymongo import ReturnDocument

from backend.config import get_settings
from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.match import Match


COLLECTION = "matches"
ACCEPTED_AI_GATE_DECISIONS = ("compatible", "possible_equivalent")


def _apply_visible_match_gate(q: dict[str, Any]) -> dict[str, Any]:
    """Ορατά: AI-verified (accepted) Ή quick candidates (πριν το AI)."""
    s = get_settings()
    if s.match_ai_gate_enabled:
        gate_clause = {"$or": [
            {"ai_gate_decision": {"$in": list(ACCEPTED_AI_GATE_DECISIONS)},
             "ai_gate_confidence": {"$gte": s.match_ai_gate_min_confidence}},
            {"gate_status": "candidate"},
        ]}
        q["$and"] = list(q.get("$and") or []) + [gate_clause]
    return q


async def _list_unique_tenders(
    db: Any,
    query: dict[str, Any],
    sort_spec: list[tuple[str, int]],
    skip: int,
    limit: int,
) -> tuple[list[dict[str, Any]], int]:
    """One row per tender, keeping its best-scoring product match.

    The underlying matches are product-level (a tender can match several
    products). The inbox is opportunity-level, so we group by tender and keep
    the best product while exposing the other matched products as metadata.
    """
    pipeline = [
        {"$match": query},
        {"$sort": {"score": -1, "matched_at": -1}},
        {"$addFields": {"_canonical_tender": {"$concat": [
            {"$ifNull": ["$tender_authority_name", ""]}, "||",
            {"$toString": {"$ifNull": ["$tender_estimated_value_eur", ""]}},
            "||",
            {"$toString": {"$ifNull": ["$tender_deadline", ""]}},
        ]}}},
        {"$group": {
            "_id": "$_canonical_tender",
            "doc": {"$first": "$$ROOT"},
            "product_count": {"$sum": 1},
            "matched_products": {"$push": {
                "id": "$_id",
                "product_id": "$product_id",
                "product_name": "$product_name",
                "product_sku": "$product_sku",
                "score": "$score",
                "user_status": "$user_status",
            }},
        }},
        {"$replaceRoot": {"newRoot": {"$mergeObjects": [
            "$doc",
            {"product_count": "$product_count",
             "matched_products": {"$slice": ["$matched_products", 10]}},
        ]}}},
        {"$unset": "_canonical_tender"},
        {"$sort": dict(sort_spec)},
        {"$facet": {
            "items": [{"$skip": skip}, {"$limit": limit}],
            "total": [{"$count": "count"}],
        }},
    ]
    rows = await db[COLLECTION].aggregate(pipeline).to_list(1)
    if not rows:
        return [], 0
    result = rows[0]
    total = (result.get("total") or [{}])[0].get("count", 0)
    return result.get("items") or [], int(total)


async def upsert_match(match: Match) -> dict[str, Any]:
    """Upsert by (tender_id, product_id) — refresh score, never overwrite
    user_status / user_notes / user_feedback_at on existing rows."""
    db = get_db()
    incoming = match.to_mongo()
    incoming.pop("_id", None)
    incoming.pop("created_at", None)

    preserve_on_update = {"user_status", "user_notes", "user_feedback_at", "notified_at"}
    set_on_insert = {"created_at": utcnow()}
    set_fields: dict[str, Any] = {}
    for k, v in incoming.items():
        if k in preserve_on_update:
            set_on_insert.setdefault(k, v)
            continue
        set_fields[k] = v
    set_fields["updated_at"] = utcnow()

    return await db[COLLECTION].find_one_and_update(
        {"tender_id": match.tender_id, "product_id": match.product_id},
        {"$set": set_fields, "$setOnInsert": set_on_insert},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )


async def delete_unreviewed_pair(
    user_id: ObjectId,
    tender_id: ObjectId,
    product_id: ObjectId,
) -> int:
    """Remove a stale match only if the user has not acted on it yet."""
    res = await get_db()[COLLECTION].delete_one(
        {
            "user_id": user_id,
            "tender_id": tender_id,
            "product_id": product_id,
            "user_status": "new",
        }
    )
    return int(res.deleted_count or 0)


async def mark_products_deleted(
    user_id: ObjectId,
    product_ids: list[ObjectId],
    deleted_at: datetime,
) -> int:
    if not product_ids:
        return 0
    res = await get_db()[COLLECTION].update_many(
        {"user_id": user_id, "product_id": {"$in": product_ids}},
        {"$set": {"product_deleted_at": deleted_at, "updated_at": utcnow()}},
    )
    return int(res.modified_count or 0)


async def restore_products(user_id: ObjectId, product_ids: list[ObjectId]) -> int:
    if not product_ids:
        return 0
    res = await get_db()[COLLECTION].update_many(
        {"user_id": user_id, "product_id": {"$in": product_ids}},
        {"$unset": {"product_deleted_at": ""}, "$set": {"updated_at": utcnow()}},
    )
    return int(res.modified_count or 0)


async def list_for_user(
    user_id: ObjectId,
    *,
    user_status: str | None = None,
    min_score: float = 0.0,
    tender_id: ObjectId | None = None,
    limit: int = 50,
    skip: int = 0,
    sort: str = "score",
    authority: str | None = None,
    region: str | None = None,
    source: str | None = None,
    cpv_prefix: str | None = None,
    value_min: float | None = None,
    value_max: float | None = None,
    floor_value_min: float | None = None,
    deadline_days: int | None = None,
    future_only: bool = False,
    q: str | None = None,
    product_kind: str | None = None,
    unique_tenders: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    import re
    from datetime import timedelta

    db = get_db()
    query: dict[str, Any] = _apply_visible_match_gate(
        {"user_id": user_id, "score": {"$gte": min_score}, "product_deleted_at": None}
    )
    if user_status:
        query["user_status"] = user_status
    if tender_id is not None:
        query["tender_id"] = tender_id
    if authority:
        query["tender_authority_name"] = {"$regex": re.escape(authority.strip()), "$options": "i"}
    if region:
        query["tender_region"] = region
    if source:
        query["tender_source"] = source
    if cpv_prefix:
        digits = "".join(ch for ch in cpv_prefix if ch.isdigit())
        if digits:
            query["tender_cpv_codes"] = {"$regex": "^" + re.escape(digits)}
    if value_min is not None and value_min > 0:
        cond: dict[str, Any] = {"$gte": value_min}
        if value_max is not None:
            cond["$lte"] = value_max
        query["tender_estimated_value_eur"] = cond
    elif value_min is None and value_max is not None:
        query["tender_estimated_value_eur"] = {"$lte": value_max}
    elif value_min is None and floor_value_min:
        # Enterprise floor προφίλ: κόβει ΜΟΝΟ ό,τι είναι ΓΝΩΣΤΑ κάτω από το
        # όριο. Τα άγνωστης αξίας μένουν (τίμια αποχή — μην κρύψεις μεγάλο
        # έργο επειδή δεν διαβάστηκε το ποσό).
        query["$or"] = [
            {"tender_estimated_value_eur": {"$gte": float(floor_value_min)}},
            {"tender_estimated_value_eur": None},
            {"tender_estimated_value_eur": {"$exists": False}},
        ]
    # value_min == 0 (ρητό «όλα») → κανένα φίλτρο αξίας.
    if deadline_days is not None:
        now = utcnow()
        query["tender_deadline"] = {
            "$gte": now,
            "$lte": now + timedelta(days=int(deadline_days)),
        }
    if future_only:
        # Default UX: ΜΟΝΟ ενεργοί διαγωνισμοί με γνωστή μελλοντική
        # προθεσμία. Ληγμένα ή χωρίς ημερομηνία → include_expired.
        query.setdefault("$and", []).append(
            {"tender_deadline": {"$gte": utcnow()}})
    if q:
        query["tender_title"] = {"$regex": re.escape(q.strip()), "$options": "i"}
    if product_kind:
        query["product_kind"] = product_kind
    total = await db[COLLECTION].count_documents(query)
    if sort == "deadline":
        sort_spec = [("tender_deadline", 1), ("score", -1)]
    elif sort == "value":
        sort_spec = [("tender_estimated_value_eur", -1), ("score", -1)]
    else:
        sort_spec = [("score", -1), ("matched_at", -1)]
    if unique_tenders:
        return await _list_unique_tenders(db, query, sort_spec, skip, limit)
    cursor = (
        db[COLLECTION]
        .find(query)
        .sort(sort_spec)
        .skip(skip)
        .limit(limit)
    )
    return [d async for d in cursor], total


async def get_for_user(user_id: ObjectId, match_id: str) -> dict[str, Any] | None:
    if not ObjectId.is_valid(match_id):
        return None
    return await get_db()[COLLECTION].find_one(
        {"_id": ObjectId(match_id), "user_id": user_id, "product_deleted_at": None}
    )


async def update_user_feedback(
    user_id: ObjectId,
    match_id: str,
    *,
    user_status: str | None = None,
    user_notes: str | None = None,
) -> dict[str, Any] | None:
    if not ObjectId.is_valid(match_id):
        return None
    set_fields: dict[str, Any] = {
        "user_feedback_at": utcnow(),
        "updated_at": utcnow(),
    }
    if user_status is not None:
        set_fields["user_status"] = user_status
    if user_notes is not None:
        set_fields["user_notes"] = user_notes
    return await get_db()[COLLECTION].find_one_and_update(
        {"_id": ObjectId(match_id), "user_id": user_id, "product_deleted_at": None},
        {"$set": set_fields},
        return_document=ReturnDocument.AFTER,
    )


async def mark_notified(match_ids: list[ObjectId]) -> None:
    if not match_ids:
        return
    await get_db()[COLLECTION].update_many(
        {"_id": {"$in": match_ids}},
        {"$set": {"notified_at": utcnow()}},
    )


async def find_unnotified(
    user_id: ObjectId, *, min_score: float = 0.65, limit: int = 50,
    floor_value_min: float | None = None,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {
        "user_id": user_id,
        "notified_at": None,
        "score": {"$gte": min_score},
        "user_status": "new",
        "product_deleted_at": None,
    }
    if floor_value_min:
        # Enterprise floor: μη ειδοποιείς για ΓΝΩΣΤΑ μικρά — τα άγνωστα μένουν.
        query["$or"] = [
            {"tender_estimated_value_eur": {"$gte": float(floor_value_min)}},
            {"tender_estimated_value_eur": None},
            {"tender_estimated_value_eur": {"$exists": False}},
        ]
    cursor = (
        get_db()[COLLECTION]
        .find(_apply_visible_match_gate(query))
        .sort("score", -1)
        .limit(limit)
    )
    return [d async for d in cursor]


async def stats_for_user(user_id: ObjectId) -> dict[str, int]:
    db = get_db()
    pipeline = [
        {"$match": _apply_visible_match_gate({"user_id": user_id, "product_deleted_at": None})},
        {"$group": {"_id": "$user_status", "count": {"$sum": 1}}},
    ]
    out = {row["_id"]: row["count"] async for row in db[COLLECTION].aggregate(pipeline)}
    return out


async def list_dismissed_pair_keys(user_id: ObjectId) -> set[tuple[str, str]]:
    """(tender_id, product_id) ως strings για matches που ο χρήστης απέρριψε.

    Φ0.4 feedback loop: το rematch δεν ξανα-αξιολογεί dismissed ζεύγη —
    κόβει θόρυβο και LLM κόστος. Αν αλλάξει το feedback (π.χ. interested),
    το ζεύγος βγαίνει από το σύνολο και ξαναμπαίνει στη ροή.
    """
    cursor = get_db()[COLLECTION].find(
        {"user_id": user_id, "user_status": "dismissed", "product_deleted_at": None},
        {"tender_id": 1, "product_id": 1},
    )
    return {(str(d.get("tender_id")), str(d.get("product_id"))) async for d in cursor}
