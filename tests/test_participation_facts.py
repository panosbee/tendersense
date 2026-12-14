"""Evidence-locked participant facts."""
from __future__ import annotations

import asyncio

from backend.core.company_bi.participation_facts import participant_facts


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def limit(self, *args, **kwargs):
        return self

    async def to_list(self, *args, **kwargs):
        return list(self.docs)


class _Col:
    def __init__(self, docs):
        self.docs = docs

    def find(self, q, projection=None):
        return _Cursor(self.docs)


class _DB:
    def __init__(self, docs):
        self.docs = docs

    def __getitem__(self, name):
        return _Col(self.docs)


def test_participant_facts_counts_and_rows():
    db = _DB([
        {"name": "ALPHA", "status": "winner", "vat": "111", "ada": "A1"},
        {"name": "BETA", "status": "participant", "vat": None, "ada": "A2"},
        {"name": "GAMMA", "status": "rejected", "vat": "333", "ada": "A3"},
    ])
    out = asyncio.run(participant_facts(
        db, source="contract", source_id="24SYMV1", tender_id="t1"))
    assert out["count"] == 3
    assert out["winners"] == 1
    assert out["participants"] == 1
    assert out["rejected"] == 1
    assert out["quality"] == "evidence_locked"
