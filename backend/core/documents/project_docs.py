"""Pre-tender RAG: πλήρες κείμενο εγγράφων έργου (εντάξεις, αναλήψεις,
τεχνικά δελτία, διαβουλεύσεις) — πριν βγει η προκήρυξη.

Τα κείμενα προέρχονται από τη Διαύγεια (OCR-aware extract, βλ. identifiers.py)
και αποθηκεύονται + γίνονται RAG-searchable, ώστε ο πράκτορας να απαντά
«τι λέει η απόφαση ένταξης για το έργο Χ;» με citation ΑΔΑ — πριν καν
δημοσιευτεί διαγωνισμός.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.db.chroma import PDF_CHUNK_COLLECTION, get_collection
from backend.db.mongo import get_db

COLLECTION = "project_documents"
_MAX_STORED_CHARS = 500_000
_CHUNK_CHARS = 900
_CHUNK_OVERLAP = 120
_MAX_CHUNKS_PER_DOC = 400
_EMBED_BATCH = 48


def _split_plain_text(
    text: str,
    *,
    chunk_chars: int = _CHUNK_CHARS,
    overlap: int = _CHUNK_OVERLAP,
    max_chunks: int = _MAX_CHUNKS_PER_DOC,
) -> list[str]:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []
    if len(cleaned) <= chunk_chars:
        return [cleaned]
    step = max(1, chunk_chars - overlap)
    parts: list[str] = []
    for i in range(0, len(cleaned), step):
        parts.append(cleaned[i:i + chunk_chars])
        if len(parts) >= max_chunks:
            break
    return parts


def index_project_document(
    *,
    doc_kind: str,
    source_id: str,
    ada: str | None,
    title: str | None,
    text: str,
) -> int:
    """Chunk + embed + upsert εγγράφου έργου (best effort)."""
    from backend.core.embeddings.embedder import embed_texts

    parts = _split_plain_text(text)
    if not parts:
        return 0
    coll = get_collection(PDF_CHUNK_COLLECTION)
    try:
        coll.delete(where={"doc_kind": doc_kind, "source_id": str(source_id)})
    except Exception as exc:  # noqa: BLE001
        logger.warning("project_docs: stale delete failed: {}", exc)
    total = 0
    for start in range(0, len(parts), _EMBED_BATCH):
        batch = parts[start:start + _EMBED_BATCH]
        ids = [f"projdoc_{doc_kind}_{source_id}_{start + i:04d}" for i in range(len(batch))]
        metas = [{
            "doc_kind": doc_kind,
            "source": doc_kind,
            "source_id": str(source_id),
            "ada": ada,
            "title": (title or "")[:300],
            "part": start + i,
        } for i in range(len(batch))]
        try:
            embeds = embed_texts(batch)
            coll.upsert(ids=ids, embeddings=embeds, documents=batch, metadatas=metas)
            total += len(batch)
        except Exception as exc:  # noqa: BLE001
            logger.warning("project_docs: embed/upsert failed for {}: {}", source_id, exc)
    return total


async def store_project_document(
    *,
    doc_kind: str,
    source_id: str,
    ada: str | None = None,
    title: str | None = None,
    text: str,
) -> dict[str, Any]:
    """Αποθηκεύει το κείμενο (Mongo) και το κάνει RAG-searchable."""
    db = get_db()
    now = datetime.now(timezone.utc)
    stored_text = (text or "")[:_MAX_STORED_CHARS]
    await db[COLLECTION].update_one(
        {"doc_kind": doc_kind, "source_id": str(source_id)},
        {"$set": {
            "doc_kind": doc_kind,
            "source_id": str(source_id),
            "ada": ada,
            "title": title,
            "char_count": len(stored_text),
            "text": stored_text,
            "updated_at": now,
        }, "$setOnInsert": {"created_at": now}},
        upsert=True,
    )
    chunks = index_project_document(
        doc_kind=doc_kind, source_id=str(source_id), ada=ada, title=title, text=stored_text
    )
    logger.info(
        "project_docs [{}:{}]: stored {} chars, indexed {} chunks",
        doc_kind, source_id, len(stored_text), chunks,
    )
    return {"chars": len(stored_text), "chunks": chunks}


async def project_document_ids(project_key: str) -> dict[str, list[str]]:
    """(source → [source_ids]) των εγγράφων που ανήκουν σε ένα έργο.

    Πρώτα από το stage_history του έργου (άμεση αντιστοίχιση source/source_id),
    μετά από τα document_identifiers (ΟΠΣ/ΣΑΕ/ΑΔΑ) ως fallback.
    """
    db = get_db()
    proj = await db["projects"].find_one(
        {"key": project_key},
        {"stage_history": 1, "ada_refs": 1, "mis_codes": 1, "proclamations": 1},
    )
    if not proj:
        return {}
    pairs: dict[str, set[str]] = {}
    for stage in proj.get("stage_history") or []:
        src = stage.get("source")
        sid = stage.get("source_id")
        if src and sid:
            pairs.setdefault(str(src), set()).add(str(sid))
    values: set[str] = set()
    for field in ("ada_refs", "mis_codes", "proclamations"):
        for value in proj.get(field) or []:
            if value:
                values.add(str(value))
    if values:
        try:
            cursor = db["document_identifiers"].find(
                {"value": {"$in": list(values)[:80]}}, {"source": 1, "source_id": 1}
            )
            async for di in cursor:
                src = di.get("source")
                sid = di.get("source_id")
                if src and sid:
                    pairs.setdefault(str(src), set()).add(str(sid))
        except Exception as exc:  # noqa: BLE001
            logger.warning("project_docs: identifier lookup failed: {}", exc)
    return {src: sorted(ids) for src, ids in pairs.items() if ids}


async def search_project_documents(
    project_key: str,
    query: str,
    *,
    limit: int = 6,
    snippet_chars: int = 900,
) -> list[dict[str, Any]]:
    """RAG στα έγγραφα ΕΝΟΣ έργου — με ΑΔΑ/πηγή, ποτέ cross-project."""
    from backend.core.embeddings.embedder import embed_single

    if not query or not query.strip():
        return []
    pairs = await project_document_ids(project_key)
    if not pairs:
        return []
    allowed: set[tuple[str, str]] = set()
    all_ids: list[str] = []
    for src, ids in pairs.items():
        for sid in ids[:60]:
            allowed.add((src, sid))
            all_ids.append(sid)
    if not all_ids:
        return []
    try:
        coll = get_collection(PDF_CHUNK_COLLECTION)
        vec = embed_single(query.strip(), query=True)
        res = coll.query(
            query_embeddings=[vec],
            n_results=max(limit * 4, 12),
            where={"$or": [{"source_id": sid} for sid in all_ids[:80]]},
            include=["documents", "metadatas", "distances"],
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("project_docs: search failed for {}: {}", project_key, exc)
        return []
    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]
    out: list[dict[str, Any]] = []
    for text, meta, dist in zip(docs, metas, dists, strict=False):
        if not text or not meta:
            continue
        if (str(meta.get("source") or ""), str(meta.get("source_id") or "")) not in allowed:
            continue  # fail-closed: ποτέ έγγραφο άλλου έργου
        out.append({
            "doc_kind": meta.get("doc_kind") or meta.get("source"),
            "source_id": meta.get("source_id"),
            "ada": meta.get("ada"),
            "title": meta.get("title"),
            "score": round(max(0.0, 1.0 - float(dist)), 3),
            "text": text[:snippet_chars],
        })
        if len(out) >= limit:
            break
    return out
