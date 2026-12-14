from __future__ import annotations

import asyncio
from typing import Any

from bson import ObjectId

from backend.core.bid_compliance.service import (
    _candidate_text,
    _label,
    _pool,
    tenant_id_for,
)
from backend.core.embeddings.embedder import embed_texts
from backend.db.chroma import get_collection
from backend.db.mongo import get_db
from backend.models.base import utcnow

COLLECTION = "company_evidence"


def _point_id(tenant_id: ObjectId, kind: str, candidate_id: str) -> str:
    return f"company:{tenant_id}:{kind}:{candidate_id}"


async def build_company_evidence_index(user: Any, org: dict[str, Any] | None = None,
                                       db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    pool = await _pool(db, tenant_id)
    records = []
    for kind, row in pool:
        candidate_id = str(row.get("_id") or "")
        if not candidate_id:
            continue
        records.append((kind, row, candidate_id, _candidate_text(kind, row)))
    if not records:
        return {"indexed": 0, "collection": COLLECTION}
    vectors = await asyncio.to_thread(
        embed_texts, [record[3] for record in records], query=False)
    ids = [_point_id(tenant_id, kind, candidate_id)
           for kind, _row, candidate_id, _text in records]
    metadatas = [{
        "tenant_id": str(tenant_id),
        "kind": kind,
        "candidate_id": candidate_id,
        "label": _label(kind, row),
        "verification_status": row.get("verification_status") or "declared",
    } for kind, row, candidate_id, _text in records]
    documents = [text for _kind, _row, _candidate_id, text in records]
    collection = get_collection(COLLECTION)
    await asyncio.to_thread(
        collection.upsert,
        ids=ids,
        embeddings=vectors,
        metadatas=metadatas,
        documents=documents,
    )
    return {"indexed": len(records), "collection": COLLECTION}


async def _requirement_vectors(db: Any, requirements: list[dict[str, Any]]) -> list[list[float]]:
    ids = [row["_id"] for row in requirements]
    cached_rows = await db["tender_requirement_embeddings"].find(
        {"requirement_id": {"$in": ids}}).to_list(1000)
    cached = {str(row.get("requirement_id")): row for row in cached_rows}
    vectors: list[list[float] | None] = [None] * len(requirements)
    missing_indexes: list[int] = []
    missing_texts: list[str] = []
    for index, requirement in enumerate(requirements):
        row = cached.get(str(requirement["_id"]))
        if (row and row.get("fingerprint") == requirement.get("fingerprint")
                and row.get("embedding")):
            vectors[index] = list(row["embedding"])
        else:
            missing_indexes.append(index)
            missing_texts.append(str(requirement.get("text") or ""))
    if missing_texts:
        embedded = await asyncio.to_thread(embed_texts, missing_texts, query=True)
        for offset, index in enumerate(missing_indexes):
            requirement = requirements[index]
            vec = embedded[offset]
            vectors[index] = vec
            await db["tender_requirement_embeddings"].update_one(
                {"requirement_id": requirement["_id"]},
                {"$set": {
                    "requirement_id": requirement["_id"],
                    "tenant_id": requirement["tenant_id"],
                    "bid_id": requirement["bid_id"],
                    "fingerprint": requirement.get("fingerprint") or "",
                    "embedding": vec,
                    "updated_at": utcnow(),
                }},
                upsert=True,
            )
    return [vec or [] for vec in vectors]


async def semantic_scores_from_index(user: Any, requirements: list[dict[str, Any]],
                                     org: dict[str, Any] | None = None,
                                     db: Any | None = None,
                                     per_requirement: int = 12) -> dict[tuple[str, str], float]:
    if not requirements:
        return {}
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    vectors = await _requirement_vectors(db, requirements)
    collection = get_collection(COLLECTION)
    response = await asyncio.to_thread(
        collection.query,
        query_embeddings=vectors,
        n_results=per_requirement,
        where={"tenant_id": str(tenant_id)},
        include=["metadatas", "distances", "documents"],
    )
    scores: dict[tuple[str, str], float] = {}
    for metadata_row, distance_row in zip(
            response.get("metadatas") or [], response.get("distances") or []):
        for metadata, distance in zip(metadata_row or [], distance_row or []):
            kind = str(metadata.get("kind") or "")
            candidate_id = str(metadata.get("candidate_id") or "")
            if not kind or not candidate_id:
                continue
            score = max(0.0, min(1.0, 1.0 - float(distance)))
            key = (kind, candidate_id)
            scores[key] = max(score, scores.get(key, 0.0))
    return scores
