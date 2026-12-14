"""Tests: deterministic Graph Genesis VAT seed."""
from __future__ import annotations

import asyncio

from backend.core.graph.genesis import genesis_for_vat


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    async def to_list(self, limit):
        return self.rows[:limit]

    def limit(self, n):
        return self


class _Coll:
    def __init__(self, rows=None, one=None):
        self.rows = rows or []
        self.one = one

    async def find_one(self, *args, **kwargs):
        return self.one

    def find(self, *args, **kwargs):
        return _Cursor(self.rows)


class _DB:
    def __init__(self):
        self.data = {
            "market_companies": _Coll(one={
                "name": "BYTE COMPUTER",
                "cpv2": "72",
                "gemi": {"ar_gemi": "123", "status": "Ενεργή",
                         "kad": ["62092000"]},
            }),
            "graph_edges": _Coll(rows=[
                {"src": "company:094265075", "dst": "authority:ηδικα"},
                {"src": "company:094265075", "dst": "cpv:72000000"},
                {"src": "company:094265075", "dst": "company:999"},
            ]),
            "company_cards": _Coll(one=None),
        }

    def __getitem__(self, name):
        return self.data.get(name, _Coll())


def test_genesis_builds_node_and_insights():
    out = asyncio.run(genesis_for_vat(_DB(), "094265075"))
    assert out["ok"] is True
    assert out["node"] == "company:094265075"
    assert out["cpv_candidates"][0] == "72"
    assert out["counts"]["authorities"] == 1
    assert out["counts"]["cpvs"] == 1
    assert out["gemi"]["kad"] == ["62092000"]


def test_genesis_rejects_invalid_vat():
    out = asyncio.run(genesis_for_vat(_DB(), "123"))
    assert out["ok"] is False
    assert out["error"] == "invalid_vat"
