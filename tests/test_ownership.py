"""Tests for ownership/people adapters and review queue."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.investsense import ownership


def test_ownership_from_gemi_persons():
    doc = {
        "vat": "094123456",
        "name": "TEST COMPANY",
        "gemi": {"persons": [
            {"name": "ΓΙΩΡΓΟΣ ΠΑΠΑΔΟΠΟΥΛΟΣ", "pct": 60, "role": "Πρόεδρος"},
            {"name": "ΜΑΡΙΑ ΝΙΚΟΛΑΟΥ", "pct": None, "role": "Διευθύνων Σύμβουλος"},
        ]},
    }
    nodes, edges = ownership.ownership_from_market_company(doc)
    assert any(n["type"] == "person" for n in nodes)
    assert all(not n["id"].startswith("person:person:") for n in nodes)
    assert any(e["relation"] == "SHAREHOLDER_OF" and e["pct"] == 60
               for e in edges)
    assert any(e["relation"] == "CONTROLLED_BY" for e in edges)
    assert any(e["relation"] == "HAS_ROLE" for e in edges)


def test_ownership_from_market_edges():
    nodes, edges = ownership.ownership_from_market_edges([{
        "src_key": "person:test", "src_kind": "person",
        "src_label": "TEST PERSON", "dst_key": "094123456",
        "dst_kind": "company", "dst_label": "TEST COMPANY",
        "relation": "SHAREHOLDER_OF", "pct": 25,
        "source": "gemi_api", "method": "deterministic",
    }])
    assert len(nodes) == 2
    assert edges[0]["relation"] == "SHAREHOLDER_OF"
    assert edges[0]["pct"] == 25

class _ReviewCol:
    def __init__(self, pending=None):
        self.pending = pending
        self.updated = []
        self.bulk_ops = []

    async def find_one(self, query, projection=None):
        return self.pending

    async def update_one(self, query, update, upsert=False, **kw):
        self.updated.append((query, update))
        return SimpleNamespace(modified_count=1, upserted_id=None)

    async def bulk_write(self, ops, ordered=False):
        self.bulk_ops.append(list(ops))
        return SimpleNamespace(upserted_count=len(ops), modified_count=0)


class _ReviewDb(dict):
    def __getattr__(self, name):
        return self[name]


@pytest.mark.asyncio
async def test_accept_ownership_review_materializes_provenance_edge():
    candidate = {
        "_id": "review1", "kind": "ownership", "status": "pending",
        "src": {"id": "person:test-holder", "type": "person",
                "label": "TEST HOLDER"},
        "dst": {"id": "company:094123456", "type": "company",
                "label": "TEST COMPANY", "vat": "094123456"},
        "relation": "SHAREHOLDER_OF", "pct": 25,
        "source": "gemi_documents", "source_url": "https://gemi/doc",
        "evidence": "TEST HOLDER 25%",
    }
    review = _ReviewCol(candidate)
    edges = _ReviewCol()
    db = _ReviewDb({"graph_review_queue": review,
                    "market_graph_edges": edges})

    ok = await ownership.decide_review(db, "review1", accept=True,
                                       decided_by="admin")
    assert ok is True
    assert review.updated[0][1]["$set"]["status"] == "approved"
    op = edges.bulk_ops[0][0]
    edge = op._doc["$set"]
    assert edge["src_key"] == "person:test-holder"
    assert edge["dst_key"] == "094123456"
    assert edge["relation"] == "SHAREHOLDER_OF"
    assert edge["pct"] == 25
    assert edge["method"] == "human_reviewed"
    assert edge["source_url"] == "https://gemi/doc"


@pytest.mark.asyncio
async def test_reject_ownership_review_does_not_materialize():
    review = _ReviewCol({"_id": "review2", "status": "pending"})
    edges = _ReviewCol()
    db = _ReviewDb({"graph_review_queue": review,
                    "market_graph_edges": edges})

    ok = await ownership.decide_review(db, "review2", accept=False)
    assert ok is True
    assert review.updated[0][1]["$set"]["status"] == "rejected"
    assert edges.bulk_ops == []
