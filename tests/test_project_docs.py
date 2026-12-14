"""Tests — pre-tender RAG (project_docs): chunking, resolution, fail-closed."""
from __future__ import annotations

import asyncio

import backend.core.documents.project_docs as pd


class FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def __aiter__(self):
        self._i = 0
        return self

    async def __anext__(self):
        if self._i >= len(self._docs):
            raise StopAsyncIteration
        d = self._docs[self._i]
        self._i += 1
        return d


class FakeColl:
    def __init__(self, docs=None):
        self.docs = docs or []

    async def find_one(self, q, proj=None):
        for d in self.docs:
            if all(d.get(k) == v for k, v in (q or {}).items()):
                return d
        return None

    def find(self, q, proj=None):
        docs = [
            d for d in self.docs
            if all(d.get(k) == v for k, v in (q or {}).items() if not isinstance(v, dict))
        ]
        return FakeCursor(docs)


class FakeDB:
    def __init__(self, colls):
        self.colls = colls

    def __getitem__(self, name):
        return self.colls.setdefault(name, FakeColl())


def test_split_plain_text():
    parts = pd._split_plain_text("x" * 2500, chunk_chars=1000, overlap=100)
    assert len(parts) == 3
    assert all(len(p) <= 1000 for p in parts)


def test_project_document_ids_from_stage_history(monkeypatch):
    db = FakeDB({
        "projects": FakeColl([{
            "key": "ops:1",
            "stage_history": [
                {"source": "funding_calls", "source_id": "fc1"},
                {"source": "pre_tender_signals", "source_id": "ps1"},
            ],
            "ada_refs": [],
        }]),
        "document_identifiers": FakeColl([]),
    })
    monkeypatch.setattr(pd, "get_db", lambda: db)
    pairs = asyncio.run(pd.project_document_ids("ops:1"))
    assert pairs == {"funding_calls": ["fc1"], "pre_tender_signals": ["ps1"]}


def test_search_project_documents_fail_closed(monkeypatch):
    db = FakeDB({
        "projects": FakeColl([{
            "key": "ops:1",
            "stage_history": [{"source": "funding_calls", "source_id": "fc1"}],
            "ada_refs": [],
        }]),
    })
    monkeypatch.setattr(pd, "get_db", lambda: db)

    class Coll:
        def query(self, **kwargs):
            return {
                "documents": [["κείμενο άλλου έργου"]],
                "metadatas": [[{"source": "funding_calls", "source_id": "OTHER",
                                "doc_kind": "funding_calls"}]],
                "distances": [[0.1]],
            }

    monkeypatch.setattr(pd, "get_collection", lambda name: Coll())
    import backend.core.embeddings.embedder as embedder

    monkeypatch.setattr(embedder, "embed_single", lambda text, query=False: [0.1])
    out = asyncio.run(pd.search_project_documents("ops:1", "προϋπολογισμός"))
    assert out == []  # fail-closed: ποτέ έγγραφο άλλου έργου


def test_project_documents_tool_registered():
    from backend.core.agent.tools import (
        AUTHORITY_TOOL_NAMES,
        TOOL_SPECS,
        _TOOL_REGISTRY,
    )

    names = {s["function"]["name"] for s in TOOL_SPECS}
    assert "search_project_documents" in names
    assert "search_project_documents" in _TOOL_REGISTRY
    assert "search_project_documents" in AUTHORITY_TOOL_NAMES
