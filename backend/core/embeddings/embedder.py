"""Embedding provider boundary for Chroma indexing.

TenderSense stores vectors in Chroma/Qdrant. Providers:
- ``local``  (default): self-hosted multilingual model (sentence-transformers,
  free, no API limits) — intfloat/multilingual-e5-large, 1024 dims.
- ``jina`` / ``openai``: API providers (χρεώνονται, θέλουν balance).
"""
from __future__ import annotations

from typing import Sequence

import httpx
from loguru import logger
from openai import OpenAI

from backend.config import get_settings


_EMBEDDING_TIMEOUT_SEC = 45.0
_LOCAL_MODEL = None  # lazy-loaded sentence-transformers model


def _local_model():
    global _LOCAL_MODEL
    if _LOCAL_MODEL is None:
        from sentence_transformers import SentenceTransformer

        settings = get_settings()
        logger.info("embedder: loading local model {}", settings.embedding_local_model)
        _LOCAL_MODEL = SentenceTransformer(settings.embedding_local_model)
    return _LOCAL_MODEL


def _embed_local(texts: list[str], *, query: bool) -> list[list[float]]:
    model = _local_model()
    # Το E5 απαιτεί prefix: query: για ερωτήματα, passage: για κείμενα
    prefixed = [("query: " if query else "passage: ") + t for t in texts]
    embeddings = model.encode(
        prefixed,
        normalize_embeddings=True,
        show_progress_bar=False,
        batch_size=16,
    )
    out = [list(map(float, vec)) for vec in embeddings]
    return _validate_embeddings(len(texts), out)


def _validate_embeddings(text_count: int, embeddings: list[list[float]]) -> list[list[float]]:
    settings = get_settings()
    if len(embeddings) != text_count:
        raise RuntimeError(f"Embedding provider returned {len(embeddings)} vectors for {text_count} texts")
    for index, embedding in enumerate(embeddings):
        if settings.embedding_dim and len(embedding) != settings.embedding_dim:
            raise RuntimeError(
                f"Embedding {index} has dimension {len(embedding)}, expected {settings.embedding_dim}"
            )
    return embeddings


def _embed_with_jina(texts: list[str], *, query: bool) -> list[list[float]]:
    settings = get_settings()
    api_key = settings.jina_api_key
    if not api_key:
        raise RuntimeError("JINA_API_KEY is required when EMBEDDING_PROVIDER=jina")

    payload = {
        "model": settings.embedding_model,
        "input": texts,
        "task": "retrieval.query" if query else "retrieval.passage",
        "dimensions": settings.embedding_dim,
    }
    base_url = (settings.jina_api_url or settings.embedding_base_url).rstrip("/")
    url = base_url + "/embeddings"
    with httpx.Client(timeout=_EMBEDDING_TIMEOUT_SEC) as client:
        response = client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
    response.raise_for_status()
    body = response.json()
    data = sorted(body.get("data") or [], key=lambda row: int(row.get("index", 0)))
    embeddings = [list(map(float, row["embedding"])) for row in data]
    return _validate_embeddings(len(texts), embeddings)


def _embed_with_openai(texts: list[str]) -> list[list[float]]:
    settings = get_settings()
    if not settings.embedding_api_key:
        raise RuntimeError("EMBEDDING_API_KEY is required when EMBEDDING_PROVIDER=openai")
    client = OpenAI(api_key=settings.embedding_api_key, timeout=_EMBEDDING_TIMEOUT_SEC)
    response = client.embeddings.create(model=settings.embedding_model, input=texts)
    data = sorted(response.data, key=lambda row: row.index)
    embeddings = [list(map(float, row.embedding)) for row in data]
    return _validate_embeddings(len(texts), embeddings)


def embed_texts(texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
    if not texts:
        return []
    cleaned = [(t or "").strip() or " " for t in texts]
    provider = get_settings().embedding_provider
    if provider == "local":
        return _embed_local(cleaned, query=query)
    if provider == "jina":
        return _embed_with_jina(cleaned, query=query)
    if provider == "openai":
        return _embed_with_openai(cleaned)
    raise NotImplementedError(f"Embedding provider {provider!r} not implemented")


def embed_single(text: str, *, query: bool = False) -> list[float]:
    return embed_texts([text], query=query)[0]
