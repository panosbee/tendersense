"""Index tenders into Chroma for semantic matching against catalog products."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from loguru import logger

from backend.core.embeddings.embedder import embed_texts
from backend.db.chroma import TENDER_COLLECTION, get_collection
from backend.models.tender import Tender

_MAX_TEXT_SECTION_CHARS = 3_000
_MAX_ITEM_CHARS = 260
_MAX_ITEMS = 80
_MAX_DOC_CHARS = 8_000
_MAX_ENRICHED_CHARS = 4_000
_ISOLATED_INDEX_THRESHOLD = 25
_ISOLATED_WORKER_MAX_TENDERS = 50
_ISOLATED_WORKER_MAX_CHARS = 12_000
_ISOLATED_WORKER_TIMEOUT_SEC = 900
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _compact_text(value: str | None, limit: int) -> str:
    text = " ".join((value or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].strip()


def _doc_text(t: Tender) -> str:
    parts: list[str] = []
    if title := _compact_text(t.title, _MAX_TEXT_SECTION_CHARS):
        parts.append(title)
    if t.description and t.description != t.title:
        if description := _compact_text(t.description, _MAX_TEXT_SECTION_CHARS):
            parts.append(description)
    # Φ1.1 — το enriched κείμενο μπαίνει στο semantic doc (πριν ήταν μόνο
    # στη ροή tender→προϊόν, όχι στο retrieval rematch). Reindex:
    # scripts/reindex_tenders.py
    if t.enriched_text and t.enriched_text not in (t.description or ""):
        if enriched := _compact_text(t.enriched_text, _MAX_ENRICHED_CHARS):
            parts.append(enriched)
    if t.cpv_codes:
        parts.append("CPV: " + " ".join(t.cpv_codes))
    if t.items:
        parts.append(
            "; ".join(
                _compact_text(
                    f"{i.description}" + (f" ({i.quantity} {i.unit})" if i.quantity else ""),
                    _MAX_ITEM_CHARS,
                )
                for i in t.items[:_MAX_ITEMS]
            )
        )
    extra = t.extra_metadata or {}
    if loc := extra.get("location"):
        parts.append(f"Τόπος: {_compact_text(str(loc), 300)}")
    if cat := extra.get("supply_category"):
        parts.append(f"Κατηγορία: {_compact_text(str(cat), 300)}")
    return _compact_text("\n".join(p for p in parts if p), _MAX_DOC_CHARS)


def _embedding_id(t: Tender) -> str:
    return f"tender_{t.source}_{t.source_id}"


def _metadata(t: Tender) -> dict[str, Any]:
    md: dict[str, Any] = {
        "source": t.source,
        "source_id": t.source_id,
        "authority_name": t.authority_name,
        "status": t.status,
        "cpv_codes": ",".join(t.cpv_codes),
    }
    if t.title:
        md["title"] = t.title[:300]
    if t.description:
        md["description_snippet"] = (t.description or "")[:500]
    # Per-root boolean flags so the matcher can pre-filter with
    # ``where={"$or": [{"cpv_root_33": True}, ...]}`` against the
    # user's catalog domain (CatalogProfile.cpv_roots).
    roots: set[str] = set()
    for code in t.cpv_codes:
        digits = "".join(ch for ch in (code or "") if ch.isdigit())
        if len(digits) >= 2:
            roots.add(digits[:2])
    for root in roots:
        md[f"cpv_root_{root}"] = True
    md["cpv_root_count"] = len(roots)
    md["has_cpv"] = len(roots) > 0
    if t.authority_subdomain:
        md["authority_subdomain"] = t.authority_subdomain
    if t.authority_id is not None:
        md["authority_id"] = str(t.authority_id)
    if t.estimated_value_eur is not None:
        md["estimated_value_eur"] = float(t.estimated_value_eur)
    if t.deadline is not None:
        md["deadline"] = t.deadline.isoformat() if hasattr(t.deadline, "isoformat") else str(t.deadline)
    if t.published_at is not None:
        md["published_at"] = t.published_at.isoformat() if hasattr(t.published_at, "isoformat") else str(t.published_at)
    if t.url:
        md["url"] = t.url
    return md


_INDEX_BATCH_SIZE = 32  # το Qdrant server αντέχει μεγάλα batches (δεν είναι ONNX local)


def _index_tenders_in_process(tenders: Iterable[Tender]) -> int:
    all_tenders = list(tenders)
    if not all_tenders:
        return 0
    coll = get_collection(TENDER_COLLECTION)
    total = 0
    for i in range(0, len(all_tenders), _INDEX_BATCH_SIZE):
        batch = all_tenders[i : i + _INDEX_BATCH_SIZE]
        ids = [_embedding_id(t) for t in batch]
        docs = [_doc_text(t) for t in batch]
        try:
            embeds = embed_texts(docs)
        except Exception as e:
            logger.warning("tender_indexer: embed failed for batch {}: {}", i, e)
            continue
        metas = [_metadata(t) for t in batch]
        coll.upsert(ids=ids, embeddings=embeds, documents=docs, metadatas=metas)
        for t, eid in zip(batch, ids, strict=False):
            t.embedding_id = eid
        total += len(batch)
    return total


def dedupe_tenders_by_embedding_id(tenders: Iterable[Tender]) -> list[Tender]:
    unique: dict[str, Tender] = {}
    duplicates: list[str] = []
    for tender in tenders:
        embedding_id = _embedding_id(tender)
        if embedding_id in unique:
            duplicates.append(embedding_id)
        unique[embedding_id] = tender
    if duplicates:
        logger.warning(
            "tender_indexer: dropped {} duplicate embedding id(s): {}",
            len(duplicates), sorted(set(duplicates))[:10],
        )
    return list(unique.values())


def _write_worker_payload(tenders: list[Tender], directory: Path) -> Path:
    payload_path = directory / "tenders.json"
    payload = [t.model_dump(mode="json", by_alias=True) for t in tenders]
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload_path


def _run_isolated_worker(tenders: list[Tender]) -> int:
    if not tenders:
        return 0
    with tempfile.TemporaryDirectory(prefix="tendersense-index-") as temp_dir:
        payload_path = _write_worker_payload(tenders, Path(temp_dir))
        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        result = subprocess.run(
            [sys.executable, "-m", "backend.core.embeddings.tender_indexer_worker", str(payload_path)],
            cwd=_PROJECT_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=_ISOLATED_WORKER_TIMEOUT_SEC,
            check=False,
        )
    if result.returncode != 0:
        raise RuntimeError(
            "isolated tender index worker failed "
            f"exit={result.returncode} stdout={result.stdout.strip()!r} stderr={result.stderr.strip()!r}"
        )
    try:
        response = json.loads(result.stdout.strip().splitlines()[-1])
    except Exception as exc:
        raise RuntimeError(f"isolated tender index worker returned invalid output: {result.stdout!r}") from exc
    return int(response.get("indexed", 0))


def _iter_isolated_chunks(tenders: list[Tender]) -> Iterable[list[Tender]]:
    chunk: list[Tender] = []
    chunk_chars = 0
    for tender in tenders:
        doc_chars = len(_doc_text(tender))
        if chunk and (
            len(chunk) >= _ISOLATED_WORKER_MAX_TENDERS
            or chunk_chars + doc_chars > _ISOLATED_WORKER_MAX_CHARS
        ):
            yield chunk
            chunk = []
            chunk_chars = 0
        chunk.append(tender)
        chunk_chars += doc_chars
    if chunk:
        yield chunk


def _index_tenders_isolated(tenders: list[Tender]) -> int:
    total = 0
    chunks = list(_iter_isolated_chunks(tenders))
    completed = 0
    for chunk_number, chunk in enumerate(chunks, start=1):
        chunk_chars = sum(len(_doc_text(tender)) for tender in chunk)
        logger.info(
            "tender_indexer: isolated chunk {}/{} starting size={} chars={}",
            chunk_number, len(chunks), len(chunk), chunk_chars,
        )
        try:
            indexed = _run_isolated_worker(chunk)
            logger.info(
                "tender_indexer: isolated chunk {}/{} indexed {}/{} tenders",
                chunk_number, len(chunks), indexed, len(chunk),
            )
            total += indexed
            completed += len(chunk)
            continue
        except Exception as exc:
            logger.warning(
                "tender_indexer: isolated chunk {}/{} failed after {} completed tenders, retrying smaller chunks: {}",
                chunk_number, len(chunks), completed, exc,
            )

        if len(chunk) == 1:
            logger.error(
                "tender_indexer: failed to index tender source={} source_id={} after isolation retry",
                chunk[0].source, chunk[0].source_id,
            )
            continue

        midpoint = len(chunk) // 2
        total += _index_tenders_isolated(chunk[:midpoint])
        total += _index_tenders_isolated(chunk[midpoint:])
    return total


def index_tenders(tenders: Iterable[Tender], *, isolated: bool | None = None) -> int:
    all_tenders = dedupe_tenders_by_embedding_id(tenders)
    if not all_tenders:
        return 0
    # Qdrant server δεν έχει το segfault/μνήμη πρόβλημα του embedded Chroma —
    # πάντα in-process (το isolated worker path ήταν workaround για το Chroma).
    count = _index_tenders_in_process(all_tenders)
    _index_document_chunks(all_tenders)
    return count


# ── Document-chunk indexing (RAG citations for the chat agent) ──────────────
_CHUNK_CHARS = 800
_CHUNK_OVERLAP = 100
_MAX_CHUNKS_PER_TENDER = 12
_MIN_ENRICHED_CHARS = 400      # enrich only substantial documents
_MIN_DESCRIPTION_CHARS = 1500  # long listings also get chunked


def _chunk_document_text(text: str) -> list[str]:
    text = " ".join(text.split())
    if len(text) <= _CHUNK_CHARS:
        return [text]
    chunks: list[str] = []
    step = _CHUNK_CHARS - _CHUNK_OVERLAP
    for i in range(0, len(text), step):
        chunks.append(text[i : i + _CHUNK_CHARS])
        if len(chunks) >= _MAX_CHUNKS_PER_TENDER:
            break
    return chunks


def _index_document_chunks(tenders: list[Tender]) -> int:
    """Index long tender documents into the PDF-chunk collection so the chat
    agent can answer with citation-backed details from full texts.

    Best-effort: failures here must never break tender indexing.
    """
    from backend.db.chroma import PDF_CHUNK_COLLECTION

    eligible: list[tuple[Tender, str]] = []
    for t in tenders:
        source_text = ""
        if t.enriched_text and len(t.enriched_text) >= _MIN_ENRICHED_CHARS:
            source_text = t.enriched_text
        elif t.description and len(t.description) >= _MIN_DESCRIPTION_CHARS:
            source_text = t.description
        if source_text:
            eligible.append((t, source_text))
    if not eligible:
        return 0

    coll = get_collection(PDF_CHUNK_COLLECTION)
    total = 0
    for t, source_text in eligible:
        chunks = _chunk_document_text(source_text)
        ids: list[str] = []
        docs: list[str] = []
        metas: list[dict[str, Any]] = []
        for i, chunk in enumerate(chunks):
            ids.append(f"tenderchunk_{t.id}_{i:04d}" if t.id else f"tenderchunk_{t.source}_{t.source_id}_{i:04d}")
            docs.append(chunk)
            metas.append({
                "tender_id": str(t.id) if t.id else None,
                "source": t.source,
                "source_id": t.source_id,
                "title": _compact_text(t.title, 300),
                "chunk_index": i,
            })
        try:
            embeds = embed_texts(docs)
        except Exception as exc:
            logger.warning(
                "tender_indexer: chunk embed failed for {}: {}", t.source_id, exc
            )
            continue
        coll.upsert(ids=ids, embeddings=embeds, documents=docs, metadatas=metas)
        total += len(chunks)
    if total:
        logger.info("tender_indexer: indexed {} document chunks for {} tenders", total, len(eligible))
    return total


def remove_tenders(source: str, source_ids: list[str]) -> int:
    if not source_ids:
        return 0
    coll = get_collection(TENDER_COLLECTION)
    ids = [f"tender_{source}_{sid}" for sid in source_ids]
    try:
        coll.delete(ids=ids)
        return len(ids)
    except Exception as e:
        logger.warning("chroma tender delete failed: {}", e)
        return 0


def update_tender_metadata(tenders: Iterable[Tender]) -> int:
    """Refresh Chroma metadata for the given tenders without re-embedding.

    Useful for backfilling new metadata fields (e.g. ``cpv_root_*`` flags)
    after a schema change.
    """
    batch = list(tenders)
    if not batch:
        return 0
    coll = get_collection(TENDER_COLLECTION)
    ids = [_embedding_id(t) for t in batch]
    metas = [_metadata(t) for t in batch]
    try:
        coll.update(ids=ids, metadatas=metas)
        return len(ids)
    except Exception as e:
        logger.warning("chroma tender metadata update failed: {}", e)
        return 0
