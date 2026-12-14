"""Source-backed evidence retrieval for persisted matches."""
from __future__ import annotations

import asyncio
import re
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.embeddings.embedder import embed_single
from backend.core.jina.client import rerank
from backend.db.chroma import CATALOG_SOURCE_CHUNK_COLLECTION, get_collection
from backend.db.mongo import get_db
from backend.models.catalog import CatalogProduct
from backend.models.product_knowledge import ProductKnowledgeDocument
from backend.models.tender import Tender


_MAX_QUERY_CHARS = 5000
_MAX_EVIDENCE_CHARS = 900
_CATALOG_CHUNK_CANDIDATES = 28


def _clip(value: str | None, limit: int) -> str:
    text = re.sub(r"\s+", " ", (value or "")).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].strip()


def _distance_to_similarity(dist: float | None) -> float:
    if dist is None:
        return 0.0
    return max(0.0, min(1.0, 1.0 - float(dist)))


def _evidence_query(match_doc: dict[str, Any], tender: Tender, product: CatalogProduct) -> str:
    parts = [
        match_doc.get("ai_gate_required_item") or "",
        match_doc.get("ai_gate_offered_item") or "",
        match_doc.get("ai_gate_reason") or "",
        " ".join(match_doc.get("ai_gate_matched_concepts") or []),
        tender.title,
        tender.description,
        product.name,
        product.description,
        product.technical_specs,
        " ".join(product.effective_synonyms),
        " ".join(product.ai_generated_keywords),
    ]
    return _clip("\n".join(str(part) for part in parts if part), _MAX_QUERY_CHARS)


def _split_long_text(label: str, text: str, *, source_url: str | None = None) -> list[dict[str, Any]]:
    clean = (text or "").strip()
    if not clean:
        return []
    chunks: list[dict[str, Any]] = []
    paragraphs = [p.strip() for p in re.split(r"\n{2,}|(?<=\.)\s+(?=[Α-ΩA-Z0-9])", clean) if p.strip()]
    current = ""
    for paragraph in paragraphs or [clean]:
        if len(current) + len(paragraph) + 1 <= _MAX_EVIDENCE_CHARS:
            current = f"{current} {paragraph}".strip()
            continue
        if current:
            chunks.append({"source_type": "tender", "label": label, "quote": current, "url": source_url})
        current = paragraph[:_MAX_EVIDENCE_CHARS]
    if current:
        chunks.append({"source_type": "tender", "label": label, "quote": current, "url": source_url})
    return chunks[:12]


def _tender_records(tender: Tender) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if tender.title:
        records.append({"source_type": "tender", "label": "Τίτλος", "quote": tender.title, "url": tender.url})
    records.extend(_split_long_text("Περιγραφή", tender.description, source_url=tender.url))
    records.extend(_split_long_text("Enriched source", tender.enriched_text, source_url=tender.enriched_source_url or tender.url))
    for index, item in enumerate(tender.items[:40], start=1):
        qty = f" ({item.quantity} {item.unit or ''})" if item.quantity else ""
        cpv = f" CPV: {', '.join(item.cpv_codes)}" if item.cpv_codes else ""
        quote = f"{item.description}{qty}{cpv}".strip()
        if quote:
            records.append({"source_type": "tender", "label": f"Είδος {index}", "quote": quote, "url": tender.url})
    extra = tender.extra_metadata or {}
    for key, value in extra.items():
        if value is None or isinstance(value, (dict, list, tuple, set)):
            continue
        quote = _clip(str(value), _MAX_EVIDENCE_CHARS)
        if quote:
            records.append({"source_type": "tender", "label": str(key), "quote": quote, "url": tender.url})
    return records


def _local_rank(query: str, records: list[dict[str, Any]], *, top_n: int) -> list[dict[str, Any]]:
    query_terms = {term for term in re.split(r"\W+", query.casefold()) if len(term) >= 4}
    scored: list[tuple[float, dict[str, Any]]] = []
    for record in records:
        text = str(record.get("quote") or "").casefold()
        hits = sum(1 for term in query_terms if term in text)
        score = min(1.0, hits / max(4, len(query_terms) or 1))
        scored.append((score, {**record, "score": round(score, 3)}))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [record for _score, record in scored[:top_n]]


def _rerank_records_sync(query: str, records: list[dict[str, Any]], *, top_n: int) -> list[dict[str, Any]]:
    if not records:
        return []
    documents = [_clip(str(record.get("quote") or ""), _MAX_EVIDENCE_CHARS) for record in records]
    try:
        ranked = rerank(query=_clip(query, _MAX_QUERY_CHARS), documents=documents, top_n=min(top_n, len(documents)))
    except Exception as exc:  # noqa: BLE001
        logger.warning("match evidence: Jina rerank failed, using local rank: {}", exc)
        return _local_rank(query, records, top_n=top_n)
    if not ranked:
        return _local_rank(query, records, top_n=top_n)
    out: list[dict[str, Any]] = []
    used: set[int] = set()
    for result in ranked:
        if result.index < 0 or result.index >= len(records) or result.index in used:
            continue
        used.add(result.index)
        out.append({**records[result.index], "score": round(float(result.relevance_score), 3)})
        if len(out) >= top_n:
            break
    return out


async def _rank_records(query: str, records: list[dict[str, Any]], *, top_n: int) -> list[dict[str, Any]]:
    return await asyncio.to_thread(_rerank_records_sync, query, records, top_n=top_n)


async def _product_knowledge_records(
    *, user_id: ObjectId, product: CatalogProduct, top_n: int = 8
) -> list[dict[str, Any]]:
    clauses: list[dict[str, Any]] = [{"matched_sku": product.sku}, {"extracted_skus": product.sku}]
    if product.id is not None:
        clauses.append({"matched_product_id": product.id})
    docs_cursor = (
        get_db().product_knowledge_documents.find({"user_id": user_id, "$or": clauses})
        .sort([("match_confidence", -1), ("updated_at", -1)])
        .limit(20)
    )
    records: list[dict[str, Any]] = []
    async for raw_doc in docs_cursor:
        try:
            document = ProductKnowledgeDocument.model_validate(raw_doc)
        except Exception as exc:  # noqa: BLE001
            logger.warning("match evidence: malformed product knowledge doc {}: {}", raw_doc.get("_id"), exc)
            continue
        facts = [*document.facts, *document.certifications]
        for fact in facts:
            quote = ""
            page_number = None
            if fact.evidence:
                best = max(fact.evidence, key=lambda ev: ev.confidence)
                quote = best.quote
                page_number = best.page_number
            quote = quote or f"{fact.key}: {fact.value}"
            records.append({
                "source_type": "product_knowledge",
                "label": document.filename,
                "document_id": str(document.id or raw_doc.get("_id")),
                "document_type": document.document_type,
                "fact_key": fact.key,
                "fact_value": fact.value,
                "category": fact.category,
                "page_number": page_number,
                "quote": _clip(quote, _MAX_EVIDENCE_CHARS),
                "confidence": round(float(fact.confidence), 3),
            })
        if document.summary_gr:
            records.append({
                "source_type": "product_knowledge",
                "label": document.filename,
                "document_id": str(document.id or raw_doc.get("_id")),
                "document_type": document.document_type,
                "quote": _clip(document.summary_gr, _MAX_EVIDENCE_CHARS),
                "confidence": round(float(document.match_confidence), 3),
            })
    return records[: max(top_n * 4, top_n)]


def _search_catalog_source_chunks_sync(query: str, *, user_id: ObjectId) -> list[dict[str, Any]]:
    try:
        coll = get_collection(CATALOG_SOURCE_CHUNK_COLLECTION)
        if coll.count() == 0:
            return []
        embedding = embed_single(query, query=True)
        result = coll.query(
            query_embeddings=[embedding],
            n_results=_CATALOG_CHUNK_CANDIDATES,
            include=["documents", "metadatas", "distances"],
            where={"user_id": str(user_id)},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("match evidence: catalog source chunk search failed: {}", exc)
        return []
    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    records: list[dict[str, Any]] = []
    for document, metadata, distance in zip(documents, metadatas, distances):
        metadata = metadata or {}
        records.append({
            "source_type": "catalog_source_chunk",
            "label": str(metadata.get("source") or "catalog source"),
            "session_id": metadata.get("session_id"),
            "chunk_index": metadata.get("chunk_index"),
            "quote": _clip(str(document or ""), _MAX_EVIDENCE_CHARS),
            "embedding_score": round(_distance_to_similarity(distance), 3),
        })
    return records


async def _catalog_source_records(*, query: str, user_id: ObjectId, top_n: int = 6) -> list[dict[str, Any]]:
    records = await asyncio.to_thread(_search_catalog_source_chunks_sync, query, user_id=user_id)
    return await _rank_records(query, records, top_n=top_n)


async def build_match_evidence_bundle(match_doc: dict[str, Any]) -> dict[str, Any]:
    db = get_db()
    tender_raw = await db.tenders.find_one({"_id": match_doc.get("tender_id")})
    product_raw = await db.catalogs.find_one({"_id": match_doc.get("product_id"), "deleted_at": None})
    if not tender_raw or not product_raw:
        return {"tender_evidence": [], "product_evidence": [], "catalog_source_evidence": [], "source_counts": {}}

    tender = Tender.model_validate(tender_raw)
    product = CatalogProduct.model_validate(product_raw)
    query = _evidence_query(match_doc, tender, product)
    user_id = match_doc.get("user_id")
    if not isinstance(user_id, ObjectId):
        user_id = product.user_id

    tender_task = _rank_records(query, _tender_records(tender), top_n=6)
    knowledge_task = _product_knowledge_records(user_id=user_id, product=product, top_n=12)
    catalog_task = _catalog_source_records(query=query, user_id=user_id, top_n=6)
    tender_evidence, product_candidates, catalog_source_evidence = await asyncio.gather(
        tender_task, knowledge_task, catalog_task
    )
    product_evidence = await _rank_records(query, product_candidates, top_n=8)
    return {
        "query": _clip(query, 700),
        "tender_evidence": tender_evidence,
        "product_evidence": product_evidence,
        "catalog_source_evidence": catalog_source_evidence,
        "source_counts": {
            "tender": len(tender_evidence),
            "product_knowledge": len(product_evidence),
            "catalog_source_chunks": len(catalog_source_evidence),
        },
        "reranker": get_settings().jina_reranker_model,
    }


__all__ = ["build_match_evidence_bundle"]