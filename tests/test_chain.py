"""Tests for the read-only tender chain resolver."""
from __future__ import annotations

from typing import Any

import pytest

from backend.core.investsense.chain import build_tender_chain


class _Cursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, *a, **k):
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, n):
        return self._docs[:n]

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._docs:
            raise StopAsyncIteration
        return self._docs.pop(0)


class _Coll:
    def __init__(self, docs=None, one=None, agg=None):
        self.docs = list(docs or [])
        self.one = one
        self.agg = list(agg or [])

    def find(self, *a, **k):
        return _Cursor(self.docs)

    async def find_one(self, *a, **k):
        return self.one

    def aggregate(self, *a, **k):
        return _Cursor(self.agg)


class _Db:
    def __init__(self, *, tender, awards=None, contract=None,
                 payments=None, profile=None, assessments=None):
        self._c = {
            "tenders": _Coll(one=tender),
            "tender_awards": _Coll(docs=awards or []),
            "kimdis_contracts": _Coll(one=contract),
            "kimdis_payments": _Coll(agg=payments or []),
            "company_profiles": _Coll(one=profile),
            "intel_assessments": _Coll(docs=assessments or []),
        }

    def __getitem__(self, key):
        return self._c[key]


def _tender() -> dict[str, Any]:
    return {
        "_id": "6a85e0195528aa2528baeecf",
        "title": "TEST TENDER",
        "authority_name": "TEST AUTHORITY",
        "source": "kimdis",
        "source_id": "26PROC000001",
        "cpv_codes": ["48000000-8"],
        "estimated_value_eur": 1000,
        "awarded_ada": "ADA-1",
        "awarded_afm": "094123456",
        "awarded_contractor": "TEST COMPANY",
        "awarded_amount_eur": 900,
    }


@pytest.mark.asyncio
async def test_chain_has_exact_award_and_no_fake_contract() -> None:
    db = _Db(tender=_tender())
    out = await build_tender_chain(db, "6a85e0195528aa2528baeecf")
    types = {n["type"] for n in out["nodes"]}
    assert out["available"] is True
    assert {"tender", "authority", "cpv", "award", "company"} <= types
    assert out["summary"]["has_award"] is True
    assert out["summary"]["has_contract"] is False
    assert any(m["type"] == "contract" for m in out["missing"])


@pytest.mark.asyncio
async def test_chain_links_exact_contract_and_payments() -> None:
    contract = {
        "_id": "c1",
        "adam": "24SYMV000000001",
        "refs": {"notice_adam": "26PROC000001"},
        "title": "TEST CONTRACT",
        "total_cost_without_vat": 800,
        "contractors": [{"name": "TEST COMPANY", "vat_number": "094123456"}],
    }
    db = _Db(
        tender=_tender(), contract=contract,
        payments=[{"_id": None, "count": 2, "total": 500,
                   "last": "2026-01-02"}],
        profile={"afm": "094123456", "name_el": "TEST COMPANY",
                 "legal_type": {"descr": "AE"}, "status": {"descr": "Active"}},
    )
    out = await build_tender_chain(db, "6a85e0195528aa2528baeecf")
    assert out["summary"]["has_contract"] is True
    assert out["summary"]["has_payments"] is True
    assert any(n["type"] == "contract" for n in out["nodes"])
    assert any(n["type"] == "payments" for n in out["nodes"])
