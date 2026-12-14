"""Tests — match_feedback_events (Φ1.4 Thumbs): pure builder + record."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.db.repositories import match_feedback_repo as repo

MATCH = {
    "_id": "m1", "product_id": "p1", "tender_id": "t1",
    "tender_source": "kimdis", "tender_source_id": "24SYMV-123",
    "score": 0.83, "ai_gate_decision": "compatible",
    "ai_gate_confidence": 0.87,
}


def test_build_event_same_status_is_none():
    assert repo.build_event_doc(
        user_id="u1", match=MATCH, prev_status="interested",
        new_status="interested") is None


def test_build_event_empty_new_status_is_none():
    assert repo.build_event_doc(
        user_id="u1", match=MATCH, prev_status="new",
        new_status=None) is None


def test_build_event_captures_context():
    doc = repo.build_event_doc(
        user_id="u1", match=MATCH, prev_status="new", new_status="interested")
    assert doc is not None
    assert doc["prev_status"] == "new"
    assert doc["new_status"] == "interested"
    assert doc["match_id"] == "m1"
    assert doc["product_id"] == "p1"
    assert doc["tender_source"] == "kimdis"
    assert doc["tender_source_id"] == "24SYMV-123"
    assert doc["score"] == 0.83
    assert doc["ai_gate_decision"] == "compatible"
    assert doc["ai_gate_confidence"] == 0.87
    assert doc["user_id"] == "u1"
    assert doc["created_at"] is not None


def test_build_event_revocation_recorded():
    doc = repo.build_event_doc(
        user_id="u1", match=MATCH, prev_status="dismissed", new_status="new")
    assert doc is not None and doc["new_status"] == "new"


class _Col:
    def __init__(self):
        self.docs = []

    async def insert_one(self, doc):
        self.docs.append(doc)
        return SimpleNamespace(inserted_id="x")


@pytest.fixture
def events_col(monkeypatch):
    col = _Col()
    monkeypatch.setattr(
        repo, "get_db", lambda: {repo.COLLECTION: col})
    return col


@pytest.mark.asyncio
async def test_record_event_inserts_once(events_col):
    doc = await repo.record_event(
        user_id="u1", match=MATCH, prev_status="new",
        new_status="dismissed")
    assert doc is not None
    assert len(events_col.docs) == 1
    assert events_col.docs[0]["new_status"] == "dismissed"


@pytest.mark.asyncio
async def test_record_event_noop_on_same_status(events_col):
    doc = await repo.record_event(
        user_id="u1", match=MATCH, prev_status="interested",
        new_status="interested")
    assert doc is None
    assert events_col.docs == []
