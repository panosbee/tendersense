"""Tests for the company-centered chain (step 3)."""
from __future__ import annotations

from typing import Any

import pytest

from backend.core.investsense import company_chain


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
    def __init__(self):
        self._c = {
            "market_companies": _Coll(one={
                "vat": "094149709", "name": "TEST COMPANY",
                "n_contracts": 2, "total_eur": 1000}),
            "company_profiles": _Coll(one={"name_el": "TEST COMPANY"}),
            "tender_awards": _Coll(docs=[{
                "award_afs": "x", "award_afm": "094149709",
                "award_ada": "ADA-1", "award_amount_eur": 500,
                "award_date": "2026-01-01",
            }]),
            "kimdis_contracts": _Coll(docs=[{
                "adam": "24SYMV1", "title": "TEST CONTRACT",
                "total_cost_without_vat": 400,
                "contract_signed_date": "2026-02-01",
            }]),
            "kimdis_payments": _Coll(agg=[{
                "_id": "24SYMV1", "count": 2, "total": 300,
                "last": "2026-03-01",
            }]),
            "tenders": _Coll(docs=[]),
        }

    def __getitem__(self, key):
        return self._c[key]


@pytest.mark.asyncio
async def test_company_chain_uses_exact_vat_and_contracts(monkeypatch) -> None:
    async def _owner(db, vat, name=""):
        return [], []

    monkeypatch.setattr(company_chain, "load_ownership", _owner)
    out = await company_chain.build_company_chain(
        _Db(), "094149709", limit_contracts=5)
    assert out["available"] is True
    assert out["summary"]["contracts"] == 1
    assert out["summary"]["awards"] == 1
    assert out["summary"]["payments"] == 1
    types = {n["type"] for n in out["nodes"]}
    assert {"company", "award", "contract", "payments"} <= types
    assert any(e["relation"] == "SUPPLIED_BY" for e in out["edges"])
