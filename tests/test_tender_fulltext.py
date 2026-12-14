"""Tests — tender full-text RAG (page-aware chunking + sections)."""
from __future__ import annotations

from backend.core.documents import tender_fulltext as tf
from backend.core.documents.pdf_extractor import ExtractedDocument, ExtractedPage
from backend.models.tender import Tender


class FakeColl:
    def __init__(self, docs, metas, dists):
        self._docs = docs
        self._metas = metas
        self._dists = dists
        self.deleted: list = []

    def query(self, **kwargs):
        return {
            "documents": [self._docs],
            "metadatas": [self._metas],
            "distances": [self._dists],
        }

    def delete(self, **kwargs):
        self.deleted.append(kwargs)


def test_chunk_pages_tracks_pages_and_skips_empty():
    pages = [
        {"page": 1, "text": "Σελίδα ένα " * 10, "ocr": False},
        {"page": 2, "text": "   ", "ocr": False},
        {"page": 3, "text": "Σελίδα τρία", "ocr": True},
    ]
    chunks = tf.chunk_pages(pages, chunk_chars=50, overlap=10)
    assert chunks
    assert {c["page"] for c in chunks} == {1, 3}
    assert any(c["ocr"] for c in chunks if c["page"] == 3)
    assert all(c["part"] >= 0 for c in chunks)


def test_chunk_pages_respects_cap():
    pages = [{"page": i, "text": "x" * 500, "ocr": False} for i in range(1, 60)]
    chunks = tf.chunk_pages(pages, chunk_chars=100, overlap=0, max_chunks=25)
    assert len(chunks) == 25


def test_rag_sections_formats_with_pages(monkeypatch):
    fake = FakeColl(
        docs=["Ποσό εγγυητικής 2% επί της αξίας", "Δικαιολογητικά συμμετοχής: υπεύθυνη δήλωση"],
        metas=[{"page": 12, "chunk_index": 0}, {"page": 4, "chunk_index": 1}],
        dists=[0.1, 0.2],
    )
    monkeypatch.setattr(tf, "get_collection", lambda name: fake)
    import backend.core.embeddings.embedder as embedder

    monkeypatch.setattr(embedder, "embed_single", lambda text, query=False: [0.0, 1.0])
    out = tf.rag_sections("tid-1", [("Εγγυήσεις", "εγγυητική"), ("Δικαιολογητικά", "δήλωση")])
    assert "[Εγγυήσεις] σελ. 12" in out
    assert "[Δικαιολογητικά] σελ. 4" in out


def test_rag_sections_empty_on_failure(monkeypatch):
    def boom(name):
        raise RuntimeError("qdrant down")

    monkeypatch.setattr(tf, "get_collection", boom)
    assert tf.rag_sections("tid-1") == ""


def test_analyzer_prompt_includes_rag_section():
    from backend.core.agents.tender_analyzer import _build_user_prompt

    tender = Tender(source="manual", source_id="t1", authority_name="Δήμος", title="Έργο")
    doc = ExtractedDocument(
        source_path=None,  # type: ignore[arg-type]
        pages=[ExtractedPage(page_number=1, text="Κείμενο διακήρυξης", used_ocr=False)],
        total_pages=1,
    )
    prompt = _build_user_prompt(
        tender, doc, [], "από PDF", "[Εγγυήσεις] σελ. 12: «2% εγγυητική»"
    )
    assert "RAG — με σελίδες" in prompt
    assert "σελ. 12" in prompt


def test_cite_requirements_best_match(monkeypatch):
    fake = FakeColl(
        docs=["Ποσό εγγύησης 2% της αξίας", "Άσχετο κείμενο"],
        metas=[{"page": 19}, {"page": 3}],
        dists=[0.1, 0.9],
    )
    monkeypatch.setattr(tf, "get_collection", lambda name: fake)
    import backend.core.embeddings.embedder as embedder

    monkeypatch.setattr(embedder, "embed_texts", lambda texts, query=False: [[0.1] for _ in texts])
    out = tf.cite_requirements("tid", ["εγγύηση συμμετοχής 2%"])
    assert out[0]["page"] == 19
    assert "2%" in out[0]["snippet"]


def test_cite_requirements_handles_missing(monkeypatch):
    fake = FakeColl(docs=["ασχετο"], metas=[{"page": 1}], dists=[0.95])
    monkeypatch.setattr(tf, "get_collection", lambda name: fake)
    import backend.core.embeddings.embedder as embedder

    monkeypatch.setattr(embedder, "embed_texts", lambda texts, query=False: [[0.1] for _ in texts])
    out = tf.cite_requirements("tid", ["κάτι"])
    assert out[0] is None
