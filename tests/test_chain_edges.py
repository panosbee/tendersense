"""Tests for additive chain_edges materialization."""
from __future__ import annotations

from typing import Any

import pytest

from backend.core.investsense import chain_edges


def _chain() -> dict[str, Any]:
    return {
        "tender_id": "t1",
        "nodes": [
            {"id": "tender:t1", "type": "tender", "label": "Tender",
             "published_at": "2026-01-01T00:00:00+00:00",
             "source": "kimdis", "source_id": "P1"},
            {"id": "authority:a", "type": "authority", "label": "Authority"},
        ],
        "edges": [
            {"from": "tender:t1", "to": "authority:a",
             "relation": "PUBLISHED_BY", "source": "tenders",
             "confidence": 1.0, "evidence": ""},
        ],
    }


def test_edge_docs_are_immutable_and_stable() -> None:
    first = chain_edges.edge_docs_from_chain(_chain())
    second = chain_edges.edge_docs_from_chain(_chain())
    assert len(first) == 1
    doc = first[0]
    assert doc["tender_id"] == "t1"
    assert doc["src"]["type"] == "tender"
    assert doc["dst"]["type"] == "authority"
    assert doc["valid_to"] is None
    assert doc["status"] == "current"
    assert doc["method"] == "exact"
    assert doc["edge_key"] == second[0]["edge_key"]


class _Col:
    def __init__(self):
        self.docs: list[dict[str, Any]] = []

    async def find_one(self, q, proj=None):
        for d in self.docs:
            if all(d.get(k) == v for k, v in q.items()):
                return d
        return None

    async def update_one(self, q, update):
        for d in self.docs:
            if all(d.get(k) == v for k, v in q.items()):
                d.update(update.get("$set") or {})
                return

    async def insert_one(self, doc):
        self.docs.append(dict(doc))


class _Db:
    def __init__(self):
        self.c = _Col()

    def __getitem__(self, name):
        return self.c


@pytest.mark.asyncio
async def test_persist_is_idempotent_and_supersedes_on_change() -> None:
    db = _Db()
    docs = chain_edges.edge_docs_from_chain(_chain())
    first = await chain_edges.persist_edges(db, docs)
    assert first["inserted"] == 1
    second = await chain_edges.persist_edges(db, docs)
    assert second["unchanged"] == 1
    assert len(db.c.docs) == 1

    changed = chain_edges.edge_docs_from_chain(_chain())
    changed[0]["evidence_quote"] = "new evidence"
    # Recompute the content-addressed key as the builder would.
    changed[0]["content_hash"] = chain_edges._content_hash(changed[0])
    changed[0]["identity_key"] = chain_edges._identity(changed[0])
    changed[0]["edge_key"] = (
        changed[0]["identity_key"] + ":" + changed[0]["content_hash"])
    res = await chain_edges.persist_edges(db, changed)
    assert res["superseded"] == 1
    assert res["inserted"] == 1
    assert len(db.c.docs) == 2
    assert db.c.docs[0]["valid_to"] is not None
    assert db.c.docs[0]["status"] == "superseded"

class _Cursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, *args, **kwargs):
        return self

    def limit(self, n):
        self.docs = self.docs[:n]
        return self

    def __aiter__(self):
        self._it = iter(self.docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class _TendersCol:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, projection=None):
        last = (query.get("_id") or {}).get("$gt")
        rows = [d for d in self.docs
                if last is None or d["_id"] > last]
        return _Cursor(rows)


class _StateCol:
    def __init__(self):
        self.docs = {}

    async def find_one(self, query, projection=None):
        return self.docs.get(query["_id"])

    async def update_one(self, query, update, upsert=False, **kw):
        key = query["_id"]
        self.docs.setdefault(key, {}).update(update.get("$set") or {})


class _HistDb:
    def __init__(self, tenders):
        self.cols = {"tenders": _TendersCol(tenders),
                     chain_edges.STATE: _StateCol()}

    def __getitem__(self, name):
        return self.cols[name]


@pytest.mark.asyncio
async def test_historical_cursor_is_separate(monkeypatch):
    from bson import ObjectId

    ids = [ObjectId("507f1f77bcf86cd799439011"),
           ObjectId("507f1f77bcf86cd799439012"),
           ObjectId("507f1f77bcf86cd799439013")]
    db = _HistDb([{"_id": i} for i in ids])

    async def fake_build(db_arg, tid, dry_run=True):
        return {"inserted": 1, "unchanged": 0, "superseded": 0}

    monkeypatch.setattr(chain_edges, "build_for_tender", fake_build)
    out = await chain_edges.build_historical_chain_edges(
        db, limit=2, dry_run=False)
    assert out["built"] == 2
    assert out["last_tender_id"] == str(ids[1])
    state = db.cols[chain_edges.STATE].docs[chain_edges.HISTORICAL_STATE_ID]
    assert state["last_tender_id"] == str(ids[1])
    assert chain_edges.STATE_ID not in db.cols[chain_edges.STATE].docs

class _MatCursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, *args, **kwargs):
        return self

    def limit(self, n):
        self.docs = self.docs[:n]
        return self

    def __aiter__(self):
        self._it = iter(self.docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class _MatEdges:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, projection=None):
        return _MatCursor(self.docs)


class _MatTenders:
    async def find_one(self, query, projection=None):
        return {"_id": query["_id"], "title": "Tender X",
                "authority_name": "Authority X", "source": "kimdis",
                "source_id": "P1", "estimated_value_eur": 100}


class _MatDb:
    def __init__(self, rows):
        self.cols = {chain_edges.CHAIN_EDGES: _MatEdges(rows),
                     "tenders": _MatTenders()}

    def __getitem__(self, name):
        return self.cols[name]


@pytest.mark.asyncio
async def test_materialized_tender_chain_reconstructs_graph():
    oid = "507f1f77bcf86cd799439011"
    rows = [
        {"src": {"id": "tender:" + oid, "type": "tender", "label": "Tender X",
                 "url": "https://tender"},
         "dst": {"id": "authority:A", "type": "authority", "label": "Authority X"},
         "relation": "PUBLISHED_BY", "source": "tenders", "confidence": 1.0,
         "source_url": "https://tender", "evidence_quote": ""},
        {"src": {"id": "tender:" + oid, "type": "tender", "label": "Tender X"},
         "dst": {"id": "award:ADAM", "type": "award", "label": "ADAM",
                 "link": "https://award"},
         "relation": "AWARDED_AS", "source": "tender_awards",
         "confidence": 0.9, "source_url": "https://award"},
        {"src": {"id": "award:ADAM", "type": "award", "label": "ADAM"},
         "dst": {"id": "company:094123456", "type": "company",
                 "label": "TEST COMPANY", "url": "https://company"},
         "relation": "AWARDED_TO", "source": "tender_awards",
         "confidence": 0.9, "source_url": "https://award"},
    ]
    out = await chain_edges.build_materialized_tender_chain(
        _MatDb(rows), oid)
    assert out is not None
    assert out["storage"] == "materialized"
    assert out["summary"]["has_award"] is True
    assert out["summary"]["has_company"] is True
    assert out["summary"]["edges"] == 3
    assert any(e["relation"] == "AWARDED_TO" for e in out["edges"])
    assert any(n["type"] == "company" for n in out["nodes"])

async def _mat_to_list(self, n=None):
    return self.docs[:n] if n else self.docs


_MatCursor.to_list = _mat_to_list

def test_award_link_is_kept_as_source_url():
    chain = {
        "tender_id": "t1",
        "nodes": [
            {"id": "tender:t1", "type": "tender", "label": "Tender",
             "published_at": "2026-01-01T00:00:00+00:00"},
            {"id": "award:A1", "type": "award", "label": "A1",
             "link": "https://diavgeia.gov.gr/doc/A1"},
        ],
        "edges": [{
            "from": "tender:t1", "to": "award:A1",
            "relation": "AWARDED_AS", "source": "tender_awards",
            "confidence": 1.0, "evidence": "A1",
        }],
    }
    out = chain_edges.edge_docs_from_chain(chain)
    assert out[0]["source_url"] == "https://diavgeia.gov.gr/doc/A1"
