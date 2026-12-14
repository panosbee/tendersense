"""Unit tests for ingestion normalizer helpers (deterministic paths only)."""
from __future__ import annotations

import pytest

import backend.core.ingestion.normalizer as normalizer_module
from backend.core.ingestion.normalizer import build_catalog_text_chunks


@pytest.fixture(autouse=True)
def no_jina_segmenter(monkeypatch):
    """Force the deterministic chunking path — no network calls in unit tests."""

    def _fail(*args, **kwargs):
        raise RuntimeError("segmenter disabled in tests")

    monkeypatch.setattr(normalizer_module, "segment_text", _fail)


class TestChunking:
    def test_short_text_single_chunk(self):
        chunks = build_catalog_text_chunks("Σύντομο κείμενο")
        assert chunks == ["Σύντομο κείμενο"]

    def test_long_text_splits_with_overlap(self):
        text = " ".join(["προϊόν"] * 600)
        chunks = build_catalog_text_chunks(text)
        assert len(chunks) > 1
        assert all(ch.strip() for ch in chunks)
        # overlap: last chunk starts inside the previous chunk's territory
        prev = chunks[0]
        assert prev[-CHUNK_OVERLAP:] in chunks[1]

    def test_page_marker_splits(self):
        pad = "κατάλογος " * 100  # > MAX_CHARS_PER_CHUNK total across 3 pages
        text = f"\n\n[PAGE 1]\n{pad}A\n\n[PAGE 2]\n{pad}B\n\n[PAGE 3]\n{pad}C"
        chunks = build_catalog_text_chunks(text)
        assert len(chunks) == 3
        assert "[PAGE 2]" in chunks[1]
        assert "[PAGE 3]" in chunks[2]

    def test_all_chunks_within_max_chars(self):
        text = " ".join(["προϊόν"] * 2000)
        chunks = build_catalog_text_chunks(text)
        for ch in chunks:
            assert len(ch) <= normalizer_module.MAX_CHARS_PER_CHUNK + normalizer_module.CHUNK_OVERLAP_CHARS + 10


CHUNK_OVERLAP = normalizer_module.CHUNK_OVERLAP_CHARS
