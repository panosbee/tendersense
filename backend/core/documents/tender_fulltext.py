"""Πλήρες κείμενο διακήρυξης → αποθήκευση + RAG chunks με σελίδες.

Η ροή (όπως ισχύει πλέον):
1. OCR extract — το `pdf_extractor` εξάγει σελίδα-σελίδα (PyMuPDF, με
   αυτόματο Tesseract fallback για scanned σελίδες).
2. Persist — εδώ: `tender_documents` collection (πλήρες κείμενο + σελίδες).
3. Chunk + RAG — page-aware chunks στο Qdrant `tender_pdf_chunks` (ΧΩΡΙΣ
   το παλιό όριο των 12 chunks) ώστε το chat και ο Analyzer να απαντούν
   με citations σελίδας αντί να διαβάζουν ένα τεράστιο, κολοβωμένο κείμενο.
4. Query — `rag_sections()`: στοχευμένες ερωτήσεις (εγγυήσεις,
   δικαιολογητικά, τεχνικές προδιαγραφές…) που τροφοδοτούν τον Analyzer
   με τα ΣΩΣΤΑ αποσπάσματα, όχι head/tail truncation.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.db.chroma import PDF_CHUNK_COLLECTION, get_collection
from backend.db.mongo import get_db

COLLECTION = "tender_documents"

_MAX_STORED_CHARS = 2_000_000     # όριο ασφαλείας ανά έγγραφο (Mongo doc < 16MB)
_CHUNK_CHARS = 900
_CHUNK_OVERLAP = 120
_MAX_CHUNKS_PER_DOC = 1500
_EMBED_BATCH = 48

# Οι στοχευμένες ερωτήσεις του Analyzer — κάθε μία φέρνει τα σωστά
# αποσπάσματα ακόμη κι αν είναι στη «μέση» ενός 300σέλιδου τεύχους.
# Στοχευμένες ερωτήσεις τιμολόγησης (Price Intelligence) — πίνακες τιμών
# και οικονομικά στοιχεία που δεν υπάρχουν στο listing.
PRICE_RAG_QUERIES: list[tuple[str, str]] = [
    ("Ενδεικτικός προϋπολογισμός", "ενδεικτικός προϋπολογισμός τιμές μονάδας ποσότητες πίνακας"),
    ("Τιμολόγιο προσφοράς", "τιμολόγιο προσφοράς τιμή μονάδας χωρίς ΦΠΑ οικονομική προσφορά"),
    ("Τρόπος πληρωμής", "τρόπος πληρωμής ρήτρα αναπροσαρμογής τιμών τιμαριθμική"),
]

# Στοχευμένες ερωτήσεις σύνταξης προσφοράς (Proposal Drafter)
PROPOSAL_RAG_QUERIES: list[tuple[str, str]] = [
    ("Δικαιολογητικά συμμετοχής", "δικαιολογητικά συμμετοχής υποβολή φάκελος έγγραφα"),
    ("Εγγυήσεις", "εγγυητική συμμετοχής καλής εκτέλεσης ποσό ποσοστό"),
    ("Τεχνικές απαιτήσεις", "τεχνικές προδιαγραφές απαιτήσεις συμμόρφωση"),
    ("Ποινικές ρήτρες", "ποινική ρήτρα πρόστιμο καθυστέρηση όροι"),
]

ANALYZER_RAG_QUERIES: list[tuple[str, str]] = [
    ("Εγγυήσεις", "εγγυητική συμμετοχής εγγυητική καλής εκτέλεσης ποσοστό εγγύηση"),
    ("Δικαιολογητικά συμμετοχής", "δικαιολογητικά συμμετοχής πιστοποιητικά υπεύθυνη δήλωση αποδεικτικά"),
    ("Τεχνικές προδιαγραφές", "τεχνικές προδιαγραφές ελάχιστες απαιτήσεις προϊόν εξοπλισμός"),
    ("Ποινικές ρήτρες & όροι", "ποινική ρήτρα πρόστιμο καθυστέρηση έκπτωση όροι εκτέλεσης"),
    ("Κριτήριο ανάθεσης", "κριτήριο ανάθεσης βαθμολογία σταθμίσεις βαρύτητα"),
    ("Δικαιώματα προαίρεσης", "δικαίωμα προαίρεσης παράταση προαίρεση option"),
]


def chunk_pages(
    page_texts: list[dict[str, Any]],
    *,
    chunk_chars: int = _CHUNK_CHARS,
    overlap: int = _CHUNK_OVERLAP,
    max_chunks: int = _MAX_CHUNKS_PER_DOC,
) -> list[dict[str, Any]]:
    """Page-aware chunking: κάθε chunk κουβαλά σελίδα + part.

    page_texts: [{"page": int, "text": str, "ocr": bool}, ...]
    Επιστρέφει: [{"page": int, "part": int, "text": str, "ocr": bool}, ...]
    """
    chunks: list[dict[str, Any]] = []
    step = max(1, chunk_chars - overlap)
    for item in page_texts:
        text = " ".join((item.get("text") or "").split())
        if not text:
            continue
        page = int(item.get("page") or 0)
        ocr = bool(item.get("ocr"))
        if len(text) <= chunk_chars:
            parts = [text]
        else:
            parts = []
            for i in range(0, len(text), step):
                parts.append(text[i:i + chunk_chars])
                if len(parts) >= 20:  # ασφάλεια ανά σελίδα
                    break
        for part_index, part in enumerate(parts):
            if len(chunks) >= max_chunks:
                return chunks
            chunks.append({"page": page, "part": part_index, "text": part, "ocr": ocr})
    return chunks


def delete_stale_chunks(tender_id: str, source_file: str) -> None:
    """Καθαρίζει παλιά chunks του ίδιου εγγράφου + legacy (12-chunk) ids."""
    coll = get_collection(PDF_CHUNK_COLLECTION)
    try:
        coll.delete(where={"tender_id": str(tender_id), "source_file": source_file})
    except Exception as exc:  # noqa: BLE001
        logger.warning("tender_fulltext: stale chunk delete failed: {}", exc)
    legacy_ids = [f"tenderchunk_{tender_id}_{i:04d}" for i in range(12)]
    try:
        coll.delete(ids=legacy_ids)
    except Exception:  # noqa: BLE001
        pass


def index_tender_fulltext(
    *,
    tender_id: str,
    source: str,
    source_id: str,
    title: str,
    page_texts: list[dict[str, Any]],
    source_file: str,
) -> int:
    """Chunk + embed + upsert ΟΛΟΥ του κειμένου με σελίδες (best effort)."""
    from backend.core.embeddings.embedder import embed_texts

    chunks = chunk_pages(page_texts)
    if not chunks:
        return 0
    delete_stale_chunks(tender_id, source_file)
    coll = get_collection(PDF_CHUNK_COLLECTION)
    total = 0
    for start in range(0, len(chunks), _EMBED_BATCH):
        batch = chunks[start:start + _EMBED_BATCH]
        ids = [
            f"tenderchunk_{tender_id}_p{c['page']:04d}_{c['part']:03d}"
            for c in batch
        ]
        docs = [c["text"] for c in batch]
        metas = [{
            "tender_id": str(tender_id),
            "source": source,
            "source_id": source_id,
            "title": (title or "")[:300],
            "chunk_index": start + i,
            "page": c["page"],
            "part": c["part"],
            "ocr": c["ocr"],
            "source_file": source_file,
        } for i, c in enumerate(batch)]
        try:
            embeds = embed_texts(docs)
        except Exception as exc:  # noqa: BLE001
            logger.warning("tender_fulltext: embed failed for {}: {}", source_id, exc)
            continue
        try:
            coll.upsert(ids=ids, embeddings=embeds, documents=docs, metadatas=metas)
            total += len(batch)
        except Exception as exc:  # noqa: BLE001
            logger.warning("tender_fulltext: upsert failed for {}: {}", source_id, exc)
    return total


async def store_tender_document(
    *,
    tender,
    page_texts: list[dict[str, Any]],
    source_file: str,
    method: str,
) -> dict[str, Any]:
    """Αποθηκεύει το πλήρες κείμενο (Mongo) και το κάνει RAG-searchable."""
    db = get_db()
    now = datetime.now(timezone.utc)
    full_text = "\n\n".join(
        f"--- Σελίδα {p['page']} ---\n{p['text'].strip()}"
        for p in page_texts if (p.get("text") or "").strip()
    )[:_MAX_STORED_CHARS]
    ocr_pages = [p["page"] for p in page_texts if p.get("ocr")]
    doc = {
        "tender_id": tender.id,
        "source": tender.source,
        "source_id": tender.source_id,
        "source_file": source_file,
        "method": method,
        "pages_count": len(page_texts),
        "ocr_pages": ocr_pages[:200],
        "char_count": len(full_text),
        "full_text": full_text,
        "updated_at": now,
    }
    await db[COLLECTION].update_one(
        {"tender_id": tender.id},
        {"$set": doc, "$setOnInsert": {"created_at": now}},
        upsert=True,
    )
    chunks_indexed = index_tender_fulltext(
        tender_id=str(tender.id),
        source=tender.source,
        source_id=tender.source_id,
        title=tender.title,
        page_texts=page_texts,
        source_file=source_file,
    )
    logger.info(
        "tender_fulltext [{}]: stored {} chars/{} pages ({} OCR), indexed {} chunks",
        tender.source_id, len(full_text), len(page_texts), len(ocr_pages), chunks_indexed,
    )
    return {
        "chars": len(full_text),
        "pages": len(page_texts),
        "ocr_pages": len(ocr_pages),
        "chunks": chunks_indexed,
    }


async def get_stored_document(tender_id) -> dict[str, Any] | None:
    return await get_db()[COLLECTION].find_one({"tender_id": tender_id})


def rag_sections(
    tender_id: str,
    queries: list[tuple[str, str]] | None = None,
    *,
    per_query: int = 3,
    snippet_chars: int = 420,
    max_total_chars: int = 2400,
) -> str:
    """Στοχευμένη RAG αναζήτηση στο τεύχος — formatted αποσπάσματα με σελίδες.

    Best effort: σιωπηλά κενό αν το Qdrant/embeddings αποτύχουν.
    """
    from backend.core.embeddings.embedder import embed_single

    try:
        coll = get_collection(PDF_CHUNK_COLLECTION)
    except Exception:  # noqa: BLE001
        return ""
    sections: list[str] = []
    total = 0
    for label, query in (queries or ANALYZER_RAG_QUERIES):
        try:
            vec = embed_single(query, query=True)
            res = coll.query(
                query_embeddings=[vec],
                n_results=max(per_query * 2, 6),
                where={"tender_id": str(tender_id)},
                include=["documents", "metadatas", "distances"],
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("tender_fulltext: RAG query failed for {}: {}", tender_id, exc)
            continue
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        picked = 0
        for text, meta, dist in zip(docs, metas, dists, strict=False):
            if picked >= per_query or not text:
                continue
            sim = max(0.0, 1.0 - float(dist))
            if sim < 0.25:
                continue
            page = meta.get("page")
            files = meta.get("source_file")
            ref = f"σελ. {page}" if page else (files or "")
            snippet = text[:snippet_chars].strip()
            line = f"[{label}] {ref}: «{snippet}»"
            if total + len(line) > max_total_chars:
                break
            sections.append(line)
            total += len(line)
            picked += 1
    return "\n".join(sections)


def cite_requirements(
    tender_id: str,
    requirements: list[str],
    *,
    min_sim: float = 0.35,
    snippet_chars: int = 260,
) -> list[dict[str, Any] | None]:
    """Batch RAG: για κάθε απαίτηση → το καλύτερο chunk του τεύχους.

    Επιστρέφει ίδιο μήκος λίστα: {"page", "source_file", "score", "snippet"}
    ή None. Ένα batch embedding για όλες τις απαιτήσεις (γρήγορο).
    """
    from backend.core.embeddings.embedder import embed_texts

    texts = [(r or "").strip()[:400] for r in requirements]
    if not any(texts):
        return [None for _ in texts]
    try:
        coll = get_collection(PDF_CHUNK_COLLECTION)
        vecs = embed_texts([t or " " for t in texts], query=True)
        res = coll.query(
            query_embeddings=vecs,
            n_results=3,
            where={"tender_id": str(tender_id)},
            include=["documents", "metadatas", "distances"],
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("tender_fulltext: cite_requirements failed for {}: {}", tender_id, exc)
        return [None for _ in texts]
    doc_lists = res.get("documents") or []
    meta_lists = res.get("metadatas") or []
    dist_lists = res.get("distances") or []
    out: list[dict[str, Any] | None] = []
    for i in range(len(texts)):
        docs = doc_lists[i] if i < len(doc_lists) else []
        metas = meta_lists[i] if i < len(meta_lists) else []
        dists = dist_lists[i] if i < len(dist_lists) else []
        best: dict[str, Any] | None = None
        for doc, meta, dist in zip(docs, metas, dists, strict=False):
            if not doc:
                continue
            sim = max(0.0, 1.0 - float(dist))
            if sim >= min_sim:
                best = {
                    "page": meta.get("page"),
                    "source_file": meta.get("source_file"),
                    "score": round(sim, 3),
                    "snippet": doc[:snippet_chars].strip(),
                }
                break
        out.append(best)
    return out
