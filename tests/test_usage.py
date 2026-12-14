"""Tests για usage metering + AI consultant validation."""
from __future__ import annotations

import pytest

from backend.core import usage
from backend.core.company_bi.consultant import validate_cards


async def _aiter(docs):
    for d in docs:
        yield d


class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    def __aiter__(self):
        return _aiter(self._docs)


class _Coll:
    def __init__(self):
        self.docs: list[dict] = []

    async def find_one_and_update(self, flt, update, upsert=False, return_document=None):
        for d in self.docs:
            if all(d.get(k) == v for k, v in flt.items()):
                d["count"] = int(d.get("count", 0)) + int(update["$inc"]["count"])
                return dict(d)
        if not upsert:
            return None
        doc = {**flt, "count": int(update["$inc"]["count"])}
        self.docs.append(doc)
        return dict(doc)

    def find(self, flt):
        return _Cursor([d for d in self.docs
                        if all(d.get(k) == v for k, v in flt.items())])


@pytest.fixture()
def fake_db(monkeypatch):
    db = {"usage_counters": _Coll()}
    monkeypatch.setattr(usage, "get_db", lambda: db)
    return db


@pytest.mark.asyncio
async def test_bump_and_get_month(fake_db) -> None:
    assert await usage.bump("u1", "ai_actions") == 1
    assert await usage.bump("u1", "ai_actions") == 2
    assert await usage.bump("u2", "api_calls", 5) == 5
    got = await usage.get_month("u1")
    assert got == {"ai_actions": 2}
    assert await usage.get_month("u2") == {"api_calls": 5}


@pytest.mark.asyncio
async def test_remaining(monkeypatch, fake_db) -> None:
    class _User:
        id = "u1"

    assert await usage.remaining(_User(), "ai_actions", 100) == 100
    await usage.bump("u1", "ai_actions", 3)
    assert await usage.remaining(_User(), "ai_actions", 100) == 97
    assert await usage.remaining(_User(), "ai_actions", None) is None


def test_validate_cards_cleans_and_limits() -> None:
    data = {
        "cards": [
            {"title": "Κάρτα Α", "finding": "Χάνεις στο 60%", "action": "Κάνε Χ", "evidence": "funnel"},
            {"title": "Ελλιπής", "finding": "χωρίς action"},  # πέφτει
            "not-a-dict",  # πέφτει
            {"title": "Β", "finding": "f", "action": "a", "evidence": ""},
        ],
        "needs_data": ["ΑΦΜ", "", "τιμοκατάλογος", "x", "y", "z"],  # κόβεται στα 4, χωρίς κενά
    }
    out = validate_cards(data)
    assert [c["title"] for c in out["cards"]] == ["Κάρτα Α", "Β"]
    assert out["needs_data"] == ["ΑΦΜ", "τιμοκατάλογος", "x", "y"]


def test_validate_cards_empty_payload() -> None:
    out = validate_cards({})
    assert out == {"cards": [], "needs_data": []}
