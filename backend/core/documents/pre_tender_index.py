"""Pre-tender RAG — semantic index για σήματα/χρηματοδοτήσεις/διαβουλεύσεις/TED.

ΓΙΑΤΙ: ο Scout πρέπει να κάνει semantic recall ΠΡΙΝ βγει διαγωνισμός —
όχι μόνο στα tenders (που έχουν ήδη δικό τους index + inline matching).
Εδώ μπαίνουν τα κείμενα των πηγών που «προαναγγέλλουν» έργα, ώστε το
catalog του χρήστη να μπορεί να τα «ρωτήσει» με embeddings.

Persistence: Qdrant collection ``pre_tender_docs`` (βλ. backend/db/chroma.py).
Incremental: κάθε Mongo doc παίρνει ``rag_indexed_at``· το ``index_pending``
πιάνει ό,τι νέο/αλλαγμένο υπάρχει — ιδανικό για scheduler κάθε λίγα λεπτά.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.db.chroma import PRE_TENDER_COLLECTION, get_collection
from backend.db.mongo import get_db

_CHUNK_CHARS = 900
_CHUNK_OVERLAP = 120
# Pre-tender recall χρειάζεται την ΟΥΣΙΑ (τίτλος+περιγραφή), όχι ολόκληρο
# το έγγραφο: 6 chunks × 900 chars = 5.4k chars ανά item. Με 24 chunks το
# backfill γινόταν 4× πιο αργό χωρίς πραγματικό όφελος στο matching.
_MAX_CHUNKS = 6
_DOC_TEXT_LIMIT = 6000
_EMBED_BATCH = 48

# Κάθε corpus: Mongo collection, id πεδίο, πεδία κειμένου, CPV πεδίο, ημερομηνία.
CORPORA: dict[str, dict[str, Any]] = {
    "signal": {
        "mongo": "pre_tender_signals",
        "id_field": "ada",
        "text_fields": ("subject", "enriched_text"),
        "cpv_field": None,
        "date_field": "pub_date",
        "url_field": "url",
        "title_field": "subject",
    },
    "funding": {
        "mongo": "funding_calls",
        "id_field": "ada",
        "text_fields": ("subject", "enriched_text"),
        "cpv_field": "cpv_codes",
        "date_field": "pub_date",
        "url_field": "url",
        "title_field": "subject",
    },
    "deliberation": {
        "mongo": "deliberations",
        "id_field": "guid",
        "text_fields": ("title", "description"),
        "cpv_field": None,
        "date_field": "pub_date",
        "url_field": "url",
        "title_field": "title",
    },
    "ted": {
        "mongo": "ted_notices",
        "id_field": "publication_number",
        "text_fields": ("title", "description", "description_el"),
        "cpv_field": "cpv_codes",
        "date_field": "publication_date",
        "url_field": "html_url",
        "title_field": "title",
    },
}


def _compact(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].strip()


def _split_text(text: str) -> list[str]:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []
    if len(cleaned) <= _CHUNK_CHARS:
        return [cleaned]
    step = max(1, _CHUNK_CHARS - _CHUNK_OVERLAP)
    parts: list[str] = []
    for i in range(0, len(cleaned), step):
        parts.append(cleaned[i:i + _CHUNK_CHARS])
        if len(parts) >= _MAX_CHUNKS:
            break
    return parts


def _item_key(corpus: str, source_id: str) -> str:
    return f"{corpus}:{source_id}"


def _doc_text(corpus: str, doc: dict[str, Any]) -> str:
    spec = CORPORA[corpus]
    parts: list[str] = []
    for field in spec["text_fields"]:
        value = doc.get(field)
        if not value:
            continue
        text = _compact(value, 4000)
        if text and text not in parts:
            parts.append(text)
    cpv_field = spec["cpv_field"]
    if cpv_field:
        cpvs = [str(c) for c in (doc.get(cpv_field) or []) if c]
        if cpvs:
            parts.append("CPV: " + " ".join(cpvs))
    return "\n".join(parts).strip()[:_DOC_TEXT_LIMIT]


def _metadata(corpus: str, doc: dict[str, Any]) -> dict[str, Any]:
    spec = CORPORA[corpus]
    source_id = str(doc.get(spec["id_field"]) or "")
    md: dict[str, Any] = {
        "corpus": corpus,
        "source_id": source_id,
        "item_key": _item_key(corpus, source_id),
        "title": _compact(doc.get(spec["title_field"]), 300),
    }
    if url := doc.get(spec["url_field"]):
        md["url"] = str(url)[:500]
    if date := doc.get(spec["date_field"]):
        md["date"] = str(date)[:40]
    cpvs: list[str] = []
    if spec["cpv_field"]:
        cpvs = [str(c) for c in (doc.get(spec["cpv_field"]) or []) if c]
    if cpvs:
        md["cpv_codes"] = ",".join(cpvs[:10])
    roots: set[str] = set()
    for code in cpvs:
        digits = "".join(ch for ch in code if ch.isdigit())
        if len(digits) >= 2:
            roots.add(digits[:2])
    for root in roots:
        md[f"cpv_root_{root}"] = True
    md["has_cpv"] = bool(roots)
    return md


def _where_for_roots(cpv_roots: set[str] | None) -> dict[str, Any] | None:
    """Qdrant filter: CPV-roots του χρήστη Ή docs ΧΩΡΙΣ CPV (τίμια αποχή)."""
    if not cpv_roots:
        return None
    clauses: list[dict[str, Any]] = [{"has_cpv": False}]
    for root in sorted(cpv_roots):
        clauses.append({f"cpv_root_{root}": True})
    return {"$or": clauses}


async def index_pending_pre_tender(*, limit_per_corpus: int = 200) -> dict[str, Any]:
    """Indexάρει ό,τι νέο/αλλαγμένο δεν είναι ακόμα στο Qdrant (incremental)."""
    from backend.core.embeddings.embedder import embed_texts

    db = get_db()
    coll = get_collection(PRE_TENDER_COLLECTION)
    now = datetime.now(timezone.utc)
    stats: dict[str, Any] = {}
    total = 0
    for corpus, spec in CORPORA.items():
        pending_q: dict[str, Any] = {
            "$or": [
                {"rag_indexed_at": None},
                {"$expr": {"$gt": ["$updated_at", "$rag_indexed_at"]}},
            ]
        }
        docs = await db[spec["mongo"]].find(pending_q).sort(
            [(spec["date_field"], -1)]).limit(limit_per_corpus).to_list(limit_per_corpus)
        indexed = 0
        chunks_total = 0
        for doc in docs:
            source_id = str(doc.get(spec["id_field"]) or "")
            text = _doc_text(corpus, doc)
            if not source_id or not text:
                await db[spec["mongo"]].update_one(
                    {"_id": doc["_id"]}, {"$set": {"rag_indexed_at": now}})
                continue
            parts = _split_text(text)
            md = _metadata(corpus, doc)
            coll.delete(where={"corpus": corpus, "source_id": source_id})
            ok_chunks = 0
            for start in range(0, len(parts), _EMBED_BATCH):
                batch = parts[start:start + _EMBED_BATCH]
                ids = [f"ptd_{corpus}_{source_id}_{start + i:04d}" for i in range(len(batch))]
                metas = [dict(md, part=start + i) for i in range(len(batch))]
                try:
                    embeds = embed_texts(batch)
                    coll.upsert(ids=ids, embeddings=embeds, documents=batch, metadatas=metas)
                    ok_chunks += len(batch)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("pre_tender_index: embed/upsert failed for {} {}: {}",
                                   corpus, source_id, exc)
            if ok_chunks:
                await db[spec["mongo"]].update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"rag_indexed_at": now, "rag_chunks": ok_chunks}})
                indexed += 1
                chunks_total += ok_chunks
        stats[corpus] = {"pending": len(docs), "indexed": indexed, "chunks": chunks_total}
        total += indexed
    stats["total_indexed"] = total
    return stats


def semantic_pre_tender_candidates(
    query_texts: list[str],
    *,
    k: int = 24,
    cpv_roots: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Semantic recall: για κάθε query text, top-k docs από όλα τα corpora.

    Επιστρέφει ενοποιημένη λίστα (item_key, score=cosine similarity) ταξινομημένη.
    """
    from backend.core.embeddings.embedder import embed_texts

    queries = [_compact(q, 1200) for q in query_texts if _compact(q, 10)]
    if not queries:
        return []
    coll = get_collection(PRE_TENDER_COLLECTION)
    if coll.count() == 0:
        return []
    try:
        embeds = embed_texts(queries, query=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("pre_tender_index: query embed failed: {}", exc)
        return []
    where = _where_for_roots(cpv_roots)
    best: dict[str, dict[str, Any]] = {}
    try:
        res = coll.query(query_embeddings=embeds, n_results=k, where=where)
    except Exception as exc:  # noqa: BLE001
        logger.warning("pre_tender_index: query failed: {}", exc)
        return []
    for ids_i, dists_i, metas_i, docs_i in zip(
        res.get("ids") or [], res.get("distances") or [],
        res.get("metadatas") or [], res.get("documents") or [],
    ):
        for raw_id, dist, meta, doc in zip(ids_i, dists_i, metas_i, docs_i):
            key = str((meta or {}).get("item_key") or raw_id)
            score = 1.0 - float(dist)
            current = best.get(key)
            if current is None or score > current["score"]:
                best[key] = {
                    "item_key": key,
                    "corpus": (meta or {}).get("corpus"),
                    "source_id": (meta or {}).get("source_id"),
                    "title": (meta or {}).get("title"),
                    "url": (meta or {}).get("url"),
                    "cpv_codes": [c for c in str((meta or {}).get("cpv_codes") or "").split(",") if c],
                    "date": (meta or {}).get("date"),
                    "document": doc,
                    "score": round(score, 4),
                }
    return sorted(best.values(), key=lambda x: -x["score"])
