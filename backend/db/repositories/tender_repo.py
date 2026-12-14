"""Tender repository — Mongo persistence for crawler output."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from bson import ObjectId
from loguru import logger
from pymongo import ReturnDocument

from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.tender import Tender
from backend.core.crawler.dedup import extract_dedup_keys_from_source_fields


COLLECTION = "tenders"


async def upsert_tender(tender: Tender) -> dict[str, Any]:
    """Insert if new, otherwise merge non-destructively.

    The crawler may rediscover a tender many times. We always refresh
    `last_seen_at`, the cheap status/dates from the listing, and merge
    `extra_metadata` so detail-page enrichment is preserved across runs.

    Returns ``{"doc": <persisted>, "changed": bool}`` — ``changed`` είναι
    True ΜΟΝΟ όταν κάτι ΟΥΣΙΑΣΤΙΚΟ άλλαξε (νέο tender ή πραγματική αλλαγή
    πεδίων). Ο caller χρησιμοποιεί το flag για να index-άρει/match-άρει
    ΜΟΝΟ τα αλλαγμένα — αλλιώς τα 15-λεπτα crawls ξανα-embed-άρουν και
    ξανα-περνάνε gate ΟΛΑ τα tenders κάθε φορά (κόστος + φόρτος).
    """
    db = get_db()
    coll = db[COLLECTION]

    existing = await coll.find_one({"source": tender.source, "source_id": tender.source_id})
    now = utcnow()
    incoming = tender.to_mongo()
    incoming.pop("_id", None)
    incoming.pop("created_at", None)  # never overwrite created_at on update

    # Never zero out fields enriched by detail-fetch when re-discovering from list
    enrichment_only_keys = (
        "description",
        "estimated_value_eur",
        "published_at",
        "attachments",
        "items",
        "cpv_codes",
        "embedding_id",
        "detail_fetched",
        "last_detail_fetch_at",
        "fetch_failures",
    )
    set_on_insert = {"created_at": now}
    incoming_has_detail = bool(incoming.get("detail_fetched"))

    set_fields: dict[str, Any] = {}
    for k, v in incoming.items():
        if k in enrichment_only_keys:
            if incoming_has_detail and v not in (None, "", []):
                set_fields[k] = v
            else:
                # Listing-only rediscovery must not wipe enriched fields on update.
                set_on_insert.setdefault(k, v)
            continue
        if k == "extra_metadata":
            continue  # merged separately
        set_fields[k] = v

    if "fetch_failures" not in set_fields:
        set_on_insert.setdefault("fetch_failures", 0)
    if "detail_fetched" not in set_fields:
        set_on_insert.setdefault("detail_fetched", False)

    update: dict[str, Any] = {"$set": set_fields, "$setOnInsert": set_on_insert}
    # Merge extra_metadata via per-key $set
    extra = incoming.get("extra_metadata") or {}
    for ek, ev in extra.items():
        set_fields[f"extra_metadata.{ek}"] = ev

    dedup_keys = extract_dedup_keys_from_source_fields(
        source=tender.source,
        source_id=tender.source_id,
        title=incoming.get("title"),
        description=incoming.get("description"),
        extra_metadata=extra,
    )
    if dedup_keys:
        # addToSet equivalent — αλλά το $set αρκεί για να αντικατασταθούν
        set_fields["dedup_keys"] = dedup_keys

    # changed detection: σύγκρινε τα set_fields με το υπάρχον doc —
    # updated_at αλλάζει ΜΟΝΟ σε πραγματική αλλαγή (last_seen_at πάντα).
    changed = existing is None
    if not changed:
        for k, v in set_fields.items():
            if existing.get(k) != v:
                changed = True
                break
    if changed:
        set_fields["updated_at"] = now
    set_fields["last_seen_at"] = now

    doc = await coll.find_one_and_update(
        {"source": tender.source, "source_id": tender.source_id},
        update,
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return {"doc": doc, "changed": changed}


async def bulk_upsert_tenders(tenders: list[Tender]) -> dict[str, int]:
    """Upsert each tender and back-fill ``tender.id`` from the persisted doc.

    Επιστρέφει και ``changed_tenders`` — ΜΟΝΟ αυτά που είναι νέα ή άλλαξαν
    πραγματικά· οι callers index-άρουν/match-άρουν ΜΟΝΟ αυτά (όχι ΟΛΑ κάθε
    15 λεπτά — παλιά bug που ξανα-embed-άρε ~300 tenders ανά κύκλο).
    """
    changed_tenders: list[Tender] = []
    for t in tenders:
        res = await upsert_tender(t)
        doc = (res or {}).get("doc")
        if doc and doc.get("_id"):
            t.id = doc["_id"]
        if res and res.get("changed"):
            changed_tenders.append(t)
    logger.info("tenders synced: {} (changed {})", len(tenders), len(changed_tenders))
    return {
        "inserted": len(tenders),
        "changed_count": len(changed_tenders),
        "changed_tenders": changed_tenders,
    }


async def apply_detail_update(
    source: str,
    source_id: str,
    detail_fields: dict[str, Any],
) -> dict[str, Any] | None:
    """Apply parsed detail-page fields to a stored tender."""
    db = get_db()
    set_fields: dict[str, Any] = {
        "updated_at": utcnow(),
        "detail_fetched": True,
        "last_detail_fetch_at": utcnow(),
    }
    for k in (
        "description",
        "estimated_value_eur",
        "published_at",
        "bid_start",
        "deadline",
        "title",
    ):
        v = detail_fields.get(k)
        if v is not None and v != "":
            set_fields[k] = v
    extra = detail_fields.get("extra_metadata") or {}
    for ek, ev in extra.items():
        set_fields[f"extra_metadata.{ek}"] = ev

    doc = await db[COLLECTION].find_one_and_update(
        {"source": source, "source_id": source_id},
        {"$set": set_fields},
        return_document=ReturnDocument.AFTER,
    )
    return doc


async def increment_failure(source: str, source_id: str) -> None:
    await get_db()[COLLECTION].update_one(
        {"source": source, "source_id": source_id},
        {"$inc": {"fetch_failures": 1}, "$set": {"updated_at": utcnow()}},
    )


async def merge_extra_metadata(
    source: str, source_id: str, extra: dict[str, Any]
) -> None:
    """Merge keys into ``extra_metadata`` without touching ``detail_fetched``."""
    if not extra:
        return
    set_fields: dict[str, Any] = {"updated_at": utcnow()}
    for ek, ev in extra.items():
        set_fields[f"extra_metadata.{ek}"] = ev
    await get_db()[COLLECTION].update_one(
        {"source": source, "source_id": source_id},
        {"$set": set_fields},
    )


async def list_tenders(
    *,
    status: str | None = None,
    authority_id: ObjectId | None = None,
    source: str | None = None,
    text_query: str | None = None,
    limit: int = 50,
    skip: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    db = get_db()
    q: dict[str, Any] = {}
    if status:
        q["status"] = status
    if authority_id:
        q["authority_id"] = authority_id
    if source:
        q["source"] = source
    if text_query:
        q["$text"] = {"$search": text_query}
    # Πάντα κρύβουμε secondary duplicates από το UI list
    q["duplicate_of"] = {"$exists": False}

    total = await db[COLLECTION].count_documents(q)
    # Null-last: τα tenders ΧΩΡΙΣ deadline πάνε ΤΕΛΟΣ — ο χρήστης βλέπει
    # πρώτα όσα «λήγουν σε Ν μέρες» (Mongo null-first sort είναι χάλια UX).
    pipeline = [
        {"$match": q},
        {"$addFields": {"_has_deadline": {"$cond": [{"$eq": [{"$ifNull": ["$deadline", None]}, None]}, 1, 0]}}},
        {"$sort": {"status": 1, "_has_deadline": 1, "deadline": 1, "published_at": -1}},
        {"$skip": skip},
        {"$limit": limit},
    ]
    items = [d async for d in db[COLLECTION].aggregate(pipeline)]
    return items, total


async def get_by_id(tender_id: str) -> dict[str, Any] | None:
    if not ObjectId.is_valid(tender_id):
        return None
    return await get_db()[COLLECTION].find_one({"_id": ObjectId(tender_id)})


async def get_by_source(source: str, source_id: str) -> dict[str, Any] | None:
    return await get_db()[COLLECTION].find_one(
        {"source": source, "source_id": source_id}
    )


async def find_stale_undetailed(
    *,
    limit: int = 50,
    older_than: datetime | None = None,
) -> list[dict[str, Any]]:
    """Tenders that were discovered via list but never had their detail page
    parsed (or whose last detail fetch was before `older_than`)."""
    q: dict[str, Any] = {
        "$or": [
            {"detail_fetched": False},
            {"detail_fetched": {"$exists": False}},
        ],
        "fetch_failures": {"$lt": 5},
    }
    if older_than:
        q["$or"].append({"last_detail_fetch_at": {"$lt": older_than}})
    cursor = get_db()[COLLECTION].find(q).limit(limit)
    return [d async for d in cursor]
