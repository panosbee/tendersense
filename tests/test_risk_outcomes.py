"""Risk outcome ledger — validation and calibration readiness."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from bson import ObjectId

from backend.core.investsense import risk_outcomes as ro


class _Coll:
    def __init__(self, n=0):
        self.n = n

    async def count_documents(self, query):
        return self.n

    async def find_one(self, query):
        return None

    async def insert_one(self, doc):
        return SimpleNamespace(inserted_id="id1")


def test_invalid_outcome_rejected() -> None:
    db = {ro.COLLECTION: _Coll()}
    try:
        asyncio.run(ro.add_outcome(db, ObjectId(), {"outcome": "unknown",
                                                    "company_name": "X"}))
    except ValueError:
        pass
    else:
        raise AssertionError("invalid outcome must fail")


def test_readiness_counts_and_thresholds() -> None:
    db = {
        ro.COLLECTION: _Coll(12),
        "invest_risk_predictions": _Coll(55),
    }
    out = asyncio.run(ro.readiness(db, ObjectId()))
    assert out["manual_outcomes"] == 12
    assert out["resolved_predictions"] == 55
    assert out["calibration_ready"] is True
    assert out["manual_ready"] is False
    assert out["resolved_ready"] is True
