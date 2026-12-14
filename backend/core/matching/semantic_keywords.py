"""Semantic keyword scoring with Jina embeddings.

The deterministic ``keyword`` signal in :mod:`backend.core.matching.engine` is a
literal + fuzzy string overlap between product terms and tender text. That is
blind to cross-lingual technical synonyms that are everywhere in Greek public
tenders — e.g. a product tagged ``"CGM"`` / ``"continuous glucose monitoring"``
will not literally appear in a tender that says ``"σύστημα συνεχούς καταγραφής
γλυκόζης"`` even though they are the same thing.

This module embeds the product's key terms and the tender's text (chunked) with
Jina ``jina-embeddings-v3`` and counts how many product terms have a high-cosine
semantic match somewhere in the tender. The result blends into the keyword score
(``max(literal, semantic)`` — it can only *rescue* real matches, never lower a
literal win), which in turn raises the deterministic support that the strict
persist gate now requires.

A :class:`SemanticKeywordScorer` instance caches term embeddings per product and
chunk embeddings per tender for the lifetime of a single matching run, so a
tender that is a candidate for several products is embedded only once.
"""
from __future__ import annotations

import asyncio

import numpy as np
from loguru import logger

from backend.config import get_settings
from backend.core.embeddings.embedder import embed_texts
from backend.core.matching.engine import _build_term_corpus, _build_tender_text
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender


def _tender_key(tender: Tender) -> str:
    return f"{tender.source}:{tender.source_id}"


def _chunk_text(text: str, *, chunk_chars: int, max_chunks: int) -> list[str]:
    """Split ``text`` into word-aligned windows of roughly ``chunk_chars``."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= chunk_chars:
        return [text]
    chunks: list[str] = []
    words = text.split()
    current: list[str] = []
    size = 0
    for word in words:
        current.append(word)
        size += len(word) + 1
        if size >= chunk_chars:
            chunks.append(" ".join(current))
            current = []
            size = 0
            if len(chunks) >= max_chunks:
                return chunks
    if current and len(chunks) < max_chunks:
        chunks.append(" ".join(current))
    return chunks


def _unit_rows(vectors: list[list[float]]) -> np.ndarray:
    mat = np.asarray(vectors, dtype=np.float32)
    if mat.ndim == 1:
        mat = mat.reshape(1, -1)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0.0] = 1.0
    return mat / norms


class SemanticKeywordScorer:
    """Per-run semantic keyword scorer with embedding caches."""

    def __init__(self) -> None:
        s = get_settings()
        self.enabled: bool = bool(s.match_semantic_keyword_enabled)
        self._threshold: float = float(s.match_semantic_keyword_threshold)
        self._saturation: int = max(1, int(s.match_semantic_keyword_saturation))
        self._max_terms: int = max(1, int(s.match_semantic_keyword_max_terms))
        self._max_chunks: int = max(1, int(s.match_semantic_keyword_max_chunks))
        self._chunk_chars: int = max(120, int(s.match_semantic_keyword_chunk_chars))
        # Caches keyed by product.sku / tender key → unit-normalized matrices.
        self._term_cache: dict[str, np.ndarray | None] = {}
        self._chunk_cache: dict[str, np.ndarray | None] = {}

    # ── embeddings (cached) ────────────────────────────────────────────────
    async def _product_term_matrix(self, product: CatalogProduct) -> np.ndarray | None:
        key = product.sku or product.name
        if key in self._term_cache:
            return self._term_cache[key]
        terms = _build_term_corpus(product)[: self._max_terms]
        if not terms:
            self._term_cache[key] = None
            return None
        try:
            vectors = await asyncio.to_thread(embed_texts, terms, query=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("semantic_keywords: term embedding failed for {}: {}", key, exc)
            self._term_cache[key] = None
            return None
        matrix = _unit_rows(vectors)
        self._term_cache[key] = matrix
        return matrix

    async def _tender_chunk_matrix(self, tender: Tender) -> np.ndarray | None:
        key = _tender_key(tender)
        if key in self._chunk_cache:
            return self._chunk_cache[key]
        chunks = _chunk_text(
            _build_tender_text(tender),
            chunk_chars=self._chunk_chars,
            max_chunks=self._max_chunks,
        )
        if not chunks:
            self._chunk_cache[key] = None
            return None
        try:
            vectors = await asyncio.to_thread(embed_texts, chunks, query=False)
        except Exception as exc:  # noqa: BLE001
            logger.warning("semantic_keywords: tender embedding failed for {}: {}", key, exc)
            self._chunk_cache[key] = None
            return None
        matrix = _unit_rows(vectors)
        self._chunk_cache[key] = matrix
        return matrix

    async def _prime_tender_chunks(self, tenders: list[Tender]) -> None:
        """Embed all uncached tenders in a single batched Jina call."""
        pending: list[Tender] = []
        seen: set[str] = set()
        for tender in tenders:
            key = _tender_key(tender)
            if key in self._chunk_cache or key in seen:
                continue
            seen.add(key)
            pending.append(tender)
        if not pending:
            return
        all_chunks: list[str] = []
        spans: list[tuple[str, int, int]] = []
        for tender in pending:
            chunks = _chunk_text(
                _build_tender_text(tender),
                chunk_chars=self._chunk_chars,
                max_chunks=self._max_chunks,
            )
            key = _tender_key(tender)
            if not chunks:
                self._chunk_cache[key] = None
                continue
            start = len(all_chunks)
            all_chunks.extend(chunks)
            spans.append((key, start, len(all_chunks)))
        if not all_chunks:
            return
        try:
            vectors = await asyncio.to_thread(embed_texts, all_chunks, query=False)
        except Exception as exc:  # noqa: BLE001
            logger.warning("semantic_keywords: batched tender embedding failed: {}", exc)
            for key, _s, _e in spans:
                self._chunk_cache[key] = None
            return
        for key, start, end in spans:
            self._chunk_cache[key] = _unit_rows(vectors[start:end])

    # ── scoring ────────────────────────────────────────────────────────────
    def _score_from_matrices(
        self, term_matrix: np.ndarray, chunk_matrix: np.ndarray
    ) -> float:
        # Cosine similarity of every term against every tender chunk.
        sims = term_matrix @ chunk_matrix.T  # (n_terms, n_chunks)
        max_per_term = sims.max(axis=1)
        matched = int(np.count_nonzero(max_per_term >= self._threshold))
        if matched == 0:
            return 0.0
        return float(min(1.0, matched / self._saturation))

    async def score(self, product: CatalogProduct, tender: Tender) -> float:
        if not self.enabled:
            return 0.0
        term_matrix = await self._product_term_matrix(product)
        if term_matrix is None:
            return 0.0
        chunk_matrix = await self._tender_chunk_matrix(tender)
        if chunk_matrix is None:
            return 0.0
        return self._score_from_matrices(term_matrix, chunk_matrix)

    async def score_many(
        self, product: CatalogProduct, tenders: list[Tender]
    ) -> dict[str, float]:
        """Return ``{tender_key: semantic_score}`` for one product."""
        if not self.enabled or not tenders:
            return {}
        term_matrix = await self._product_term_matrix(product)
        if term_matrix is None:
            return {}
        await self._prime_tender_chunks(tenders)
        scores: dict[str, float] = {}
        for tender in tenders:
            chunk_matrix = self._chunk_cache.get(_tender_key(tender))
            if chunk_matrix is None:
                continue
            scores[_tender_key(tender)] = self._score_from_matrices(term_matrix, chunk_matrix)
        return scores


__all__ = ["SemanticKeywordScorer"]
