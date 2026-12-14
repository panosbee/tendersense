"""Semantic layer API — consumers του Market Graph (Phase 3).

- /api/semantic/summary: τοπίο αγοράς (sectors/technologies/funding/orgs/relations)
- /api/semantic/entity: προφίλ οντότητας + τεκμηριωμένες σχέσεις
- /api/semantic/search: αναζήτηση canonical οντοτήτων
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from backend.core.semantic.canonical import canonical_key
from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/semantic", tags=["semantic"])

_CORPORA = ("tenders", "deliberations", "pre_tender_signals", "funding_calls", "ted_notices")
_NOT_GENERIC = {"generic": {"$ne": True}}
_CANON = {"$ifNull": ["$canonical_name", "$normalized"]}


async def _top_by_type_async(db, etype: str, limit: int) -> list[dict[str, Any]]:
    rows = await db["market_entities"].aggregate([
        {"$match": {"entity_type": etype, **_NOT_GENERIC}},
        {"$group": {"_id": _CANON, "n": {"$sum": 1},
                    "docs": {"$addToSet": "$source_id"}}},
        {"$sort": {"n": -1}},
        {"$limit": limit},
    ]).to_list(limit)
    return [
        {"name": r["_id"], "n": r["n"], "docs": len(r.get("docs") or [])}
        for r in rows if r.get("_id")
    ]


@router.get("/summary")
async def semantic_summary(
    limit: int = Query(default=15, ge=5, le=50),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db()
    coverage: dict[str, Any] = {}
    for name in _CORPORA:
        coll = db[name]
        coverage[name] = {
            "ner_done": await coll.count_documents(
                {"ner_extracted_at": {"$exists": True, "$ne": None}}),
            "relations_done": await coll.count_documents(
                {"relations_extracted_at": {"$exists": True, "$ne": None}}),
        }
    relation_rows = await db["market_edges"].aggregate([
        {"$match": {"has_generic_endpoint": {"$ne": True}}},
        {"$group": {"_id": "$relation", "n": {"$sum": 1}}},
        {"$sort": {"n": -1}},
    ]).to_list(30)
    return {
        "coverage": coverage,
        "entities_total": await db["market_entities"].count_documents(_NOT_GENERIC),
        "edges_total": await db["market_edges"].count_documents(
            {"has_generic_endpoint": {"$ne": True}}),
        "sectors": await _top_by_type_async(db, "sector", limit),
        "technologies": await _top_by_type_async(db, "technology", limit),
        "funding_programs": await _top_by_type_async(db, "funding program", limit),
        "organizations": await _top_by_type_async(db, "organization", limit),
        "relations": [{"relation": r["_id"], "n": r["n"]} for r in relation_rows],
    }


@router.get("/entity")
async def semantic_entity(
    etype: str = Query(alias="type", min_length=2, max_length=40),
    name: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=30, ge=5, le=100),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db()
    key = canonical_key(etype, name) or name
    entry = await db["entity_canonical"].find_one(
        {"entity_type": etype, "normalized": key}, {"_id": 0})
    canonical_key_value = (entry or {}).get("canonical_key") or key
    canonical_name = (entry or {}).get("canonical_name") or name

    edges = await db["market_edges"].find(
        {
            "has_generic_endpoint": {"$ne": True},
            "$or": [{"src_canonical": canonical_key_value},
                    {"dst_canonical": canonical_key_value}],
        },
        {"_id": 0},
    ).sort("confidence", -1).limit(limit).to_list(limit)
    for edge in edges:  # ObjectId → str για το JSON response
        if edge.get("doc_id") is not None:
            edge["doc_id"] = str(edge["doc_id"])

    doc_ids = {str(e.get("source_id")) for e in edges if e.get("source_id")}
    return {
        "query": {"type": etype, "name": name},
        "canonical_key": canonical_key_value,
        "canonical_name": canonical_name,
        "method": (entry or {}).get("method"),
        "generic": bool((entry or {}).get("generic")),
        "edges": edges,
        "documents": sorted(doc_ids),
    }


@router.get("/search")
async def semantic_search(
    q: str = Query(min_length=2, max_length=120),
    etype: str | None = Query(default=None, alias="type"),
    limit: int = Query(default=10, ge=1, le=30),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db()
    query: dict[str, Any] = {"canonical_name": {"$regex": q.strip(), "$options": "i"}}
    if etype:
        query["entity_type"] = etype
    rows = await db["market_entities"].aggregate([
        {"$match": {**query, **_NOT_GENERIC}},
        {"$group": {"_id": {"t": "$entity_type", "c": _CANON}, "n": {"$sum": 1}}},
        {"$sort": {"n": -1}},
        {"$limit": limit},
    ]).to_list(limit)
    return {"results": [
        {"type": r["_id"]["t"], "name": r["_id"]["c"], "n": r["n"]} for r in rows
    ]}
