"""ΠΑΝΟΠΤΗΣ imports — ανέβασμα αρχείων (PDF/DOCX/XLSX) στην KB.

Αυτόνομη ροή: text extraction χωρίς εξωτερικές βιβλιοθήκες (DOCX/XLSX =
zipfile + XML), chunking, E5 embeddings, semantic search. Τα αρχεία του
ΠΑΝΟΠΤΗ είναι εσωτερικές πληροφορίες — ζουν σε ξεχωριστές collections.
"""
from __future__ import annotations

import re
import zipfile
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.ai.ict_taxonomy import classify_ict_sectors
from backend.core.embeddings.embedder import embed_texts
from backend.db.mongo import get_db

DOCS = "panoptis_docs"
CHUNKS = "panoptis_chunks"
CHUNK_SIZE = 600


def _extract_docx(data: bytes) -> str:
    with zipfile.ZipFile(__import__("io").BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    text = re.sub(r"<w:p[ >]", "\n", xml)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_xlsx(data: bytes) -> str:
    with zipfile.ZipFile(__import__("io").BytesIO(data)) as z:
        shared = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
        vals = re.findall(r"<t[^>]*>([^<]*)</t>", shared)
        return " ".join(vals)


def extract_text(filename: str, data: bytes) -> str:
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        from backend.core.ingestion.pdf_extractor import extract_pdf_text

        return (extract_pdf_text(data).text or "").strip()
    if name.endswith(".docx"):
        return _extract_docx(data)
    if name.endswith(".xlsx"):
        return _extract_xlsx(data)
    raise ValueError(f"Μη υποστηριζόμενος τύπος: {filename}")


def _chunk(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text or "")
    out: list[str] = []
    for i in range(0, len(text), CHUNK_SIZE):
        piece = text[i:i + CHUNK_SIZE].strip()
        if piece:
            out.append(piece)
    return out


async def upload_panoptis(user_id: ObjectId, files: list[tuple[str, bytes]]) -> dict[str, Any]:
    db = get_db()
    now = datetime.now(timezone.utc)
    results: list[dict[str, Any]] = []
    for filename, data in files:
        try:
            text = extract_text(filename, data)
        except ValueError as exc:
            results.append({"filename": filename, "error": str(exc)})
            continue
        if not text:
            results.append({"filename": filename, "error": "κενό κείμενο"})
            continue
        doc_id = ObjectId()
        await db[DOCS].insert_one({
            "_id": doc_id, "user_id": user_id, "filename": filename,
            "text_len": len(text), "sectors": classify_ict_sectors(text),
            "uploaded_at": now,
        })
        chunks = _chunk(text)
        embeddings = embed_texts(chunks, query=False)
        rows = [{
            "doc_id": doc_id, "user_id": user_id, "filename": filename,
            "index": i, "text": chunks[i],
            "embedding": embeddings[i] if i < len(embeddings) else [],
        } for i in range(len(chunks))]
        if rows:
            await db[CHUNKS].insert_many(rows)
        results.append({"filename": filename, "chunks": len(chunks), "sectors": classify_ict_sectors(text)})
    return {"uploaded": results}


async def search_panoptis(user_id: ObjectId, query: str, k: int = 5) -> dict[str, Any]:
    db = get_db()
    try:
        q_emb = embed_texts([query], query=True)[0]
    except Exception as exc:  # noqa: BLE001
        logger.warning("panoptis embed failed: {}", exc)
        return {"hits": []}
    cursor = db[CHUNKS].find({"user_id": user_id, "embedding.0": {"$exists": True}}, {"embedding": 1, "text": 1, "filename": 1})
    scored: list[tuple[float, str, str, str, int]] = []
    async for c in cursor:
        emb = c.get("embedding") or []
        if not emb:
            continue
        dot = sum(a * b for a, b in zip(q_emb, emb, strict=False))
        na = sum(a * a for a in q_emb) ** 0.5
        nb = sum(b * b for b in emb) ** 0.5
        sim = dot / (na * nb) if na and nb else 0.0
        scored.append((sim, c.get("filename") or "",
                       (c.get("text") or "")[:400],
                       str(c.get("doc_id") or ""),
                       int(c.get("index") or 0)))
    scored.sort(key=lambda x: -x[0])
    return {
        "hits": [
            {"score": round(s, 3), "filename": fn, "text": tx,
             "doc_id": doc_id, "index": idx}
            for s, fn, tx, doc_id, idx in scored[:k]
        ],
    }
