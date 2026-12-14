"""Regression tests for the evidence-first AI assessments layer."""
from __future__ import annotations

from typing import Any

import pytest

from backend.core.investsense import assessments


class _Cursor:
    def __init__(self, docs: list[dict[str, Any]]):
        self._docs = list(docs)

    def sort(self, *args, **kwargs):
        return self

    def limit(self, n: int):
        self._docs = self._docs[:n]
        return self

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._docs:
            raise StopAsyncIteration
        return self._docs.pop(0)


class _Coll:
    def __init__(self, docs: list[dict[str, Any]] | None = None,
                 one: dict[str, Any] | None = None):
        self.docs = list(docs or [])
        self.one = one

    def find(self, *args, **kwargs):
        return _Cursor(self.docs)

    async def find_one(self, *args, **kwargs):
        return self.one


class _Db:
    def __init__(self, tender: dict[str, Any], signals: list[dict[str, Any]]):
        self._c = {
            "tenders": _Coll(one=tender),
            "intel_market": _Coll(one=None),
            "dark_signals_raw": _Coll(docs=signals),
        }

    def __getitem__(self, key: str):
        return self._c[key]


def _tender() -> dict[str, Any]:
    return {
        "_id": "6acbae73eab6493b0e15e69d",
        "title": "IT services",
        "authority_name": "AUTHORITY TEST LTD",
        "awarded_supplier_name": "",
        "cpv_codes": ["48000000-8"],
    }


def _signal(name: str, summary: str = "source") -> dict[str, Any]:
    return {
        "_id": "signal-1",
        "source_url": "https://example.test/a",
        "sanitized_summary": summary,
        "channel_name": "example.test",
        "collected_at": "2026-10-24T10:00:00+00:00",
        "linked_entities": [{"name": name}],
    }


def test_generic_and_partial_names_are_not_strong_matches() -> None:
    assert not assessments._strong_match("η εταιρεια", "authority test ltd")
    assert not assessments._strong_match("test", "authority test ltd")
    assert assessments._strong_match("authority test ltd",
                                     "authority test ltd")


def test_graph_context_is_compact_and_exact() -> None:
    chain = {
        "available": True,
        "tender": {"title": "T", "authority_name": "A"},
        "nodes": [
            {"id": "tender:1", "type": "tender", "label": "T"},
            {"id": "company:vat", "type": "company", "label": "Co", "vat": "094123456"},
            {"id": "person:p", "type": "person", "label": "Person", "role": "CEO"},
        ],
        "edges": [
            {"from": "tender:1", "to": "company:vat",
             "relation": "AWARDED_TO", "source": "tender_awards",
             "confidence": 0.9},
            {"from": "person:p", "to": "company:vat",
             "relation": "HAS_ROLE", "source": "gemi_api",
             "confidence": 0.75},
        ],
        "missing": [{"type": "contract", "reason": "none"}],
    }
    ctx = assessments._graph_context(chain)
    assert "GRAPH CONTEXT" in ctx
    assert "AWARDED_TO" in ctx and "HAS_ROLE" in ctx
    assert "094123456" in ctx
    assert "contract" in ctx


def test_clamp_assessment_has_safe_shape() -> None:
    out = assessments._clamp_assessment({
        "relevant": True, "relevance_score": 1.7,
        "relation": "competitor_move",
        "why_it_matters": "x",
        "evidence_quotes": ["quote"],
        "entities": [{"name": "AKTOR", "role": "competitor"}],
        "confidence": -1,
        "caveats": ["check"],
        "scenarios": ["s"],
        "next_questions": ["q"],
    })
    assert out["relevance_score"] == 1.0
    assert out["confidence"] == 0.0
    assert out["relevant"] is True
    assert out["entities"] == [{"name": "AKTOR", "role": "competitor"}]


@pytest.mark.asyncio
async def test_candidate_selection_rejects_generic_placeholder() -> None:
    db = _Db(_tender(), [
        _signal("Η Εταιρεία", "unrelated"),
        _signal("AUTHORITY TEST LTD", "direct"),
    ])
    tender = await assessments._tender_context(
        db, "6acbae73eab6493b0e15e69d")
    out = await assessments._candidate_signals(db, tender)
    assert len(out) == 1
    assert out[0]["matched_entities"] == ["AUTHORITY TEST LTD"]
    assert out[0]["scope"] == "tender"
