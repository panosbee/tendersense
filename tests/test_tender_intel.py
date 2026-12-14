"""Regression tests for the tender intelligence candidate layer.

The drawer must not turn generic ``linked_entities`` into "intel". In
particular, placeholders such as «Η Εταιρεία» used to be broadcast to every
market player for unrelated articles.
"""
from __future__ import annotations

from typing import Any

import pytest

from backend.core.investsense.darkweb_linking import is_generic_entity
from backend.core.investsense.tender_intel import tender_intelligence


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


class _Collection:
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
        self._collections = {
            "tenders": _Collection(one=tender),
            "tender_awards": _Collection(),
            "dark_signals_raw": _Collection(docs=signals),
            "market_edges": _Collection(),
            "dark_whisper_syntheses": _Collection(),
            "intel_market": _Collection(),
        }

    def __getitem__(self, name: str):
        return self._collections[name]


def _tender() -> dict[str, Any]:
    return {
        "_id": "6acbae73eab6493b0e15e69d",
        "title": "IT services tender",
        "authority_name": "AUTHORITY TEST LTD",
        "awarded_supplier_name": "",
        "source_id": "26PROC000001",
        "cpv_codes": ["48000000-8"],
    }


def _signal(summary: str, entities: list[str], *, title: str = "") -> dict[str, Any]:
    return {
        "sanitized_summary": summary,
        "title": title,
        "source_url": "https://example.test/article",
        "channel_name": "example.test",
        "source_type": "rss",
        "collected_at": "2026-10-24T10:00:00+00:00",
        "linked_entities": [{"name": n, "kind": "organization"}
                            for n in entities],
        "triage_result": {},
    }


def test_generic_placeholders_are_not_entities() -> None:
    assert is_generic_entity("Η Εταιρεία")
    assert is_generic_entity("Α.Ε.")
    assert not is_generic_entity("AUTHORITY TEST LTD")


@pytest.mark.asyncio
async def test_generic_entity_noise_is_not_returned_as_intel() -> None:
    db = _Db(_tender(), [
        _signal("noise", ["Η Εταιρεία"]),
        _signal("unrelated", ["Η Εταιρεία"]),
    ])
    out = await tender_intelligence(db, tender_id="6acbae73eab6493b0e15e69d")
    assert out["available"] is False
    assert not out.get("signals")


@pytest.mark.asyncio
async def test_exact_authority_signal_keeps_full_text_and_source() -> None:
    full_summary = "A" * 1200
    db = _Db(_tender(), [
        _signal("must not be truncated", ["AUTHORITY TEST LTD"],
                title="Full article title"),
    ])
    db["dark_signals_raw"].docs[0]["sanitized_summary"] = full_summary

    out = await tender_intelligence(db, tender_id="6acbae73eab6493b0e15e69d")

    assert out["available"] is True
    assert out["signals_total"] == 1
    signal = out["signals"][0]
    assert signal["title"] == "Full article title"
    assert signal["summary"] == full_summary
    assert len(signal["summary"]) == 1200
    assert signal["url"] == "https://example.test/article"
    assert signal["entities"] == ["AUTHORITY TEST LTD"]
    assert out["related_players"] == []
    assert out["assessment_status"] == "pending"
