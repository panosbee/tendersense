"""Vector store wrapper — Qdrant (αντικατέστησε το embedded Chroma).

ΓΙΑΤΙ: το chromadb (Rust binding) έκανε segfault σε production (Hetzner
dedicated) πάνω στην collection των tenders — corrupted index και κενές
απαντήσεις. Το Qdrant είναι ξεχωριστός server (docker), production-grade,
και το interface μας παραμένει ΣΧΕΔΟΝ ίδιο (add/upsert/query/get/delete/
count/update) ώστε τα call sites να μην αλλάζουν.

Συμβατότητα scores: το Chroma με cosine επέστρεφε distance = 1 - cos_sim
(εύρος 0..2) και τα call sites έκαναν `1 - dist`. Ο wrapper επιστρέφει
"distances" = 1 - qdrant_score ώστε να μην πειράξουμε τα call sites.
"""
from __future__ import annotations

import logging
import os
import uuid
from functools import lru_cache
from typing import Any

from loguru import logger

_QDRANT_LAST_ERROR: dict | None = None


def _note_qdrant_error(operation: str, exc: Exception) -> None:
    """Record a Qdrant failure for /api/health and operators."""
    global _QDRANT_LAST_ERROR
    import time

    now = time.time()
    if (_QDRANT_LAST_ERROR is not None
            and now - float(_QDRANT_LAST_ERROR.get("at") or 0) < 30
            and _QDRANT_LAST_ERROR.get("operation") == operation):
        _QDRANT_LAST_ERROR["at"] = now
        return
    logger.error("qdrant {} failed: {}", operation, exc)
    _QDRANT_LAST_ERROR = {
        "operation": operation,
        "error": str(exc)[:300],
        "at": now,
    }


def qdrant_last_error(max_age_sec: float = 300.0) -> dict | None:
    """Return the recent Qdrant error, or None if healthy/stale."""
    import time

    if _QDRANT_LAST_ERROR is None:
        return None
    age = time.time() - float(_QDRANT_LAST_ERROR.get("at") or 0)
    if age > max_age_sec:
        return None
    return {**_QDRANT_LAST_ERROR, "age_sec": round(age, 1)}
from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from backend.config import get_settings

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")

CATALOG_COLLECTION = "catalog_products"
CATALOG_SOURCE_CHUNK_COLLECTION = "catalog_source_chunks"
TENDER_COLLECTION = "tenders"
PDF_CHUNK_COLLECTION = "tender_pdf_chunks"
CPV_COLLECTION = "cpv_codes"
# Pre-tender RAG: σήματα Διαύγειας, χρηματοδοτήσεις, διαβουλεύσεις, TED —
# πλήρες κείμενο, ώστε ο Scout να κάνει semantic recall ΠΡΙΝ βγει διαγωνισμός.
PRE_TENDER_COLLECTION = "pre_tender_docs"


@lru_cache(maxsize=1)
def get_client() -> QdrantClient:
    settings = get_settings()
    return QdrantClient(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key or None,
        timeout=300.0,
    )


# Κρατάμε το παλιό όνομα get_chroma σαν alias — κάποια call sites το
# χρησιμοποιούν ακόμα.
get_chroma = get_client


def _ensure_collection(name: str, vector_size: int) -> None:
    client = get_client()
    try:
        existing = client.get_collection(name)
    except Exception:
        existing = None
    if existing is not None:
        return
    client.create_collection(
        collection_name=name,
        vectors_config=qm.VectorParams(size=vector_size, distance=qm.Distance.COSINE),
    )


def _chroma_where_to_qdrant(where: dict[str, Any] | None) -> qm.Filter | None:
    """Μετατροπή chroma-style where σε qdrant Filter.

    Chroma: {"status": "active"} | {"$and": [...]} | {"$or": [...]} |
            {"k": {"$in": [...], "$ne": x, "$gte": n, "$lte": n}}
    """
    if not where:
        return None

    def _cond(key: str, value: Any) -> qm.FieldCondition | qm.Filter:
        if key in ("$and", "$or") and isinstance(value, list):
            subs: list[Any] = [
                _cond(k, v) for clause in value if isinstance(clause, dict) for k, v in clause.items()
            ]
            if not subs:
                return qm.Filter()
            return qm.Filter(must=subs) if key == "$and" else qm.Filter(should=subs)
        if isinstance(value, dict):
            if "$in" in value:
                vals = [_scalar(v) for v in value["$in"]]
                if not vals:
                    # κενό $in → δεν ταιριάζει τίποτα (fail-closed, όχι crash)
                    return qm.FieldCondition(key=key, match=qm.MatchValue(value=""))
                return qm.FieldCondition(key=key, match=qm.MatchAny(any=vals))
            if "$ne" in value:
                return qm.FieldCondition(key=key, match=qm.MatchExcept(**{"except": [_scalar(value["$ne"])]}))
            rng: dict[str, Any] = {}
            if "$gte" in value:
                rng["gte"] = value["$gte"]
            if "$lte" in value:
                rng["lte"] = value["$lte"]
            if "$gt" in value:
                rng["gt"] = value["$gt"]
            if "$lt" in value:
                rng["lt"] = value["$lt"]
            if rng:
                return qm.FieldCondition(key=key, range=qm.Range(**rng))
            # άγνωστος τελεστής — match με την raw τιμή
            return qm.FieldCondition(key=key, match=qm.MatchValue(value=_scalar(value)))
        return qm.FieldCondition(key=key, match=qm.MatchValue(value=_scalar(value)))

    def _scalar(v: Any) -> Any:
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return v
        return str(v)

    if "$and" in where:
        return qm.Filter(must=[_cond(k, v) for clause in where["$and"] for k, v in clause.items()])
    if "$or" in where:
        return qm.Filter(should=[_cond(k, v) for clause in where["$or"] for k, v in clause.items()])
    must = [_cond(k, v) for k, v in where.items()]
    return qm.Filter(must=must)


def _point_id(s: str) -> str:
    """Τα string ids του Chroma γίνονται ντετερμινιστικά UUID5 (το Qdrant
    δέχεται μόνο unsigned int ή UUID). Το original κρατιέται στο payload."""
    return str(uuid.uuid5(uuid.NAMESPACE_OID, str(s)))


class QdrantCollection:
    """Μιμείται το chroma Collection API (add/upsert/query/get/delete/count)."""

    def __init__(self, name: str) -> None:
        self.name = name

    def count(self) -> int:
        try:
            return get_client().count(self.name, exact=True).count
        except Exception as exc:  # noqa: BLE001
            _note_qdrant_error("count", exc)
            return 0

    def _upsert(self, ids: list[str], embeddings: list[list[float]], metadatas: list[dict], documents: list[str]) -> None:
        if not ids:
            return
        client = get_client()
        size = len(embeddings[0]) if embeddings else 0
        if size:
            _ensure_collection(self.name, size)
        points = []
        for i, raw_id in enumerate(ids):
            payload: dict[str, Any] = dict(metadatas[i] or {})
            payload["_original_id"] = str(raw_id)
            if i < len(documents) and documents[i]:
                payload["document"] = documents[i]
            points.append(qm.PointStruct(
                id=_point_id(str(raw_id)),
                vector=embeddings[i] if i < len(embeddings) else None,
                payload=payload,
            ))
        client.upsert(collection_name=self.name, points=points, wait=True)

    def add(self, *, ids, embeddings, metadatas, documents, **kwargs) -> None:
        self._upsert(list(ids), list(embeddings), list(metadatas), list(documents))

    def upsert(self, *, ids, embeddings, metadatas, documents, **kwargs) -> None:
        self._upsert(list(ids), list(embeddings), list(metadatas), list(documents))

    def update(self, *, ids, metadatas, **kwargs) -> None:
        client = get_client()
        for pid, meta in zip(ids, metadatas):
            client.set_payload(collection_name=self.name, payload=dict(meta or {}), points=[_point_id(str(pid))], wait=False)

    def query(self, *, query_embeddings, n_results=10, where=None, include=None, **kwargs) -> dict[str, Any]:
        """Chromа-style query — επιστρέφει dict με ids/distances/metadatas/documents."""
        include = include or []
        want_vectors = "embeddings" in include
        f = _chroma_where_to_qdrant(where)
        out_ids: list[list[str]] = []
        out_dists: list[list[float]] = []
        out_metas: list[list[dict]] = []
        out_docs: list[list[str]] = []
        out_vecs: list[list[list[float]]] = []
        client = get_client()
        try:
            for emb in query_embeddings:
                res = client.query_points(
                    collection_name=self.name,
                    query=emb,
                    limit=n_results,
                    query_filter=f,
                    with_payload=True,
                    with_vectors=want_vectors,
                )
                ids: list[str] = []
                dists: list[float] = []
                metas: list[dict] = []
                docs: list[str] = []
                vecs: list[list[float]] = []
                for p in res.points:
                    payload = dict(p.payload or {})
                    ids.append(str(payload.pop("_original_id", p.id)))
                    # Chroma cosine distance = 1 - cos_sim → το ίδιο εδώ
                    dists.append(1.0 - float(p.score))
                    docs.append(str(payload.pop("document", "") or ""))
                    metas.append(payload)
                    if want_vectors:
                        vecs.append(list(p.vector or []))
                out_ids.append(ids)
                out_dists.append(dists)
                out_metas.append(metas)
                out_docs.append(docs)
                out_vecs.append(vecs)
        except Exception as exc:  # noqa: BLE001
            _note_qdrant_error("query", exc)
        return {
            "ids": out_ids,
            "distances": out_dists,
            "metadatas": out_metas,
            "documents": out_docs,
            "embeddings": out_vecs,
        }

    def get(self, *, include=None, limit=10, where=None, ids=None, **kwargs) -> dict[str, Any]:
        include = include or []
        want_vectors = "embeddings" in include
        f = _chroma_where_to_qdrant(where)
        client = get_client()
        out_ids: list[str] = []
        out_metas: list[dict] = []
        out_docs: list[str] = []
        out_vecs: list[list[float]] = []
        try:
            if ids:
                point_ids = [_point_id(str(i)) for i in ids]
                res = client.retrieve(
                    collection_name=self.name, ids=point_ids,
                    with_payload=True, with_vectors=want_vectors,
                )
                for p in res:
                    payload = dict(p.payload or {})
                    out_ids.append(str(payload.pop("_original_id", p.id)))
                    out_docs.append(str(payload.pop("document", "") or ""))
                    out_metas.append(payload)
                    if want_vectors:
                        out_vecs.append(list(p.vector or []))
            else:
                res, _ = client.scroll(
                    collection_name=self.name, limit=limit,
                    scroll_filter=f, with_payload=True, with_vectors=want_vectors,
                )
                for p in res:
                    payload = dict(p.payload or {})
                    out_ids.append(str(payload.pop("_original_id", p.id)))
                    out_docs.append(str(payload.pop("document", "") or ""))
                    out_metas.append(payload)
                    if want_vectors:
                        out_vecs.append(list(p.vector or []))
        except Exception as exc:  # noqa: BLE001
            _note_qdrant_error("get", exc)
        return {
            "ids": out_ids,
            "metadatas": out_metas,
            "documents": out_docs,
            "embeddings": out_vecs,
        }

    def delete(self, *, ids=None, where=None, **kwargs) -> None:
        client = get_client()
        try:
            if ids:
                point_ids = [_point_id(str(i)) for i in ids]
                client.delete(collection_name=self.name, points_selector=point_ids, wait=True)
            elif where:
                f = _chroma_where_to_qdrant(where)
                if f is not None:
                    client.delete(
                        collection_name=self.name,
                        points_selector=qm.FilterSelector(filter=f),
                        wait=True,
                    )
        except Exception as exc:  # noqa: BLE001
            _note_qdrant_error("delete", exc)


@lru_cache(maxsize=16)
def get_collection(name: str) -> QdrantCollection:
    return QdrantCollection(name)


def delete_collection(name: str) -> None:
    """Drop μια collection (χρησιμοποιείται στα rebuild scripts)."""
    try:
        get_client().delete_collection(name)
        logger.info("qdrant collection {} dropped", name)
    except Exception as exc:  # noqa: BLE001
        logger.info("qdrant collection {} not found/drop failed: {}", name, exc)
