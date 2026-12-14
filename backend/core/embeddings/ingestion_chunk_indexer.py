"""Index extracted catalog source chunks before AI normalization."""
from __future__ import annotations

from loguru import logger

from backend.core.embeddings.embedder import embed_texts
from backend.db.chroma import CATALOG_SOURCE_CHUNK_COLLECTION, get_collection


_INDEX_BATCH_SIZE = 12


def _embedding_id(session_id: str, chunk_index: int) -> str:
    return f"catalog_source_{session_id}_{chunk_index:04d}"


def index_ingestion_chunks(
    *,
    session_id: str,
    user_id: str,
    chunks: list[str],
    source: str,
) -> int:
    cleaned_chunks = [chunk.strip() for chunk in chunks if chunk and chunk.strip()]
    if not cleaned_chunks:
        return 0

    coll = get_collection(CATALOG_SOURCE_CHUNK_COLLECTION)
    total = 0
    for start in range(0, len(cleaned_chunks), _INDEX_BATCH_SIZE):
        batch = cleaned_chunks[start : start + _INDEX_BATCH_SIZE]
        indexes = list(range(start + 1, start + len(batch) + 1))
        ids = [_embedding_id(session_id, index) for index in indexes]
        embeddings = embed_texts(batch)
        metadatas = [
            {
                "session_id": session_id,
                "user_id": user_id,
                "source": source,
                "chunk_index": str(index),
                "chars": len(chunk),
            }
            for index, chunk in zip(indexes, batch)
        ]
        coll.upsert(ids=ids, embeddings=embeddings, documents=batch, metadatas=metadatas)
        total += len(batch)

    logger.info(
        "ingestion chunks indexed: session={} chunks={} source={}",
        session_id, total, source,
    )
    return total