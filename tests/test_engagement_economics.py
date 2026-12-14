"""Tests για engagement telemetry + company economics validation."""
from __future__ import annotations

import pytest

from backend.core import engagement
from backend.core.company_bi.economics import (
    DEFAULT_BID_COST_PCT,
    defaults_for,
    normalize_sectors,
    validate_economics,
)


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

    async def insert_one(self, doc):
        self.docs.append(doc)

    def aggregate(self, pipeline):
        return _Cursor([{"_id": "status", "n": len(self.docs)}]) if self.docs else _Cursor([])


class _DB(dict):
    pass


@pytest.fixture()
def fake_db(monkeypatch):
    db = _DB({"engagement_events": _Coll()})
    monkeypatch.setattr(engagement, "get_db", lambda: db)
    return db


@pytest.mark.asyncio
async def test_record_inserts_event(fake_db) -> None:
    await engagement.record("u1", "status", source="kimdis",
                            source_id="X1", meta={"status": "interested"})
    doc = fake_db["engagement_events"].docs[0]
    assert doc["user_id"] == "u1"
    assert doc["kind"] == "status"
    assert doc["meta"]["status"] == "interested"
    assert doc["created_at"] is not None


@pytest.mark.asyncio
async def test_counts_groups_by_kind(fake_db) -> None:
    await engagement.record("u1", "status")
    counts = await engagement.counts_for_user(fake_db, "u1", days=1)
    assert counts == {"status": 1}


def test_economics_defaults_by_sector() -> None:
    d = defaults_for(["72", "45"])
    assert d["default_margin_pct"] == round((25 + 20) / 2, 1)
    assert d["bid_cost_pct_of_value"] == DEFAULT_BID_COST_PCT
    assert d["source"] == "sector_defaults"


def test_normalize_sectors_cleans() -> None:
    assert normalize_sectors(["72", "72267", "abc", "72", "4"]) == ["72"]
    assert normalize_sectors(["45x", 90, "72"]) == ["45", "90", "72"]
    assert normalize_sectors(None) == []


def test_validate_economics_clamps() -> None:
    out = validate_economics({
        "default_margin_pct": 999, "bid_cost_pct_of_value": -3,
        "team": {"bid_managers": 10**9, "presales": "x"},
        "annual_bid_budget_eur": -5,
        "priority_sectors": ["72", "72", "bad"],
        "risk_appetite": "yolo",
    })
    assert out["default_margin_pct"] == 60
    assert out["bid_cost_pct_of_value"] == 0
    assert out["team"]["bid_managers"] == 500
    assert out["team"]["presales"] == 4
    assert out["annual_bid_budget_eur"] == 0
    assert out["priority_sectors"] == ["72"]
    assert out["risk_appetite"] == "medium"
    assert out["source"] == "user"
