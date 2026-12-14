"""Tests — gate digest (Analyzer RAG-backed) στο match gate."""
from __future__ import annotations

import asyncio

import backend.core.ai.match_gate as mg
from backend.models.base import PyObjectId
from backend.models.catalog import CatalogProduct
from backend.models.match import ScoreBreakdown
from backend.models.tender import Tender

_UID = "507f1f77bcf86cd799439011"


def _tender() -> Tender:
    return Tender(
        id=PyObjectId(_UID),
        source="manual",
        source_id="t1",
        authority_name="Δήμος",
        title="Έργο",
    )


class _Cur:
    def sort(self, *a, **k):
        return self

    def limit(self, *a):
        return self

    async def to_list(self, n=None):
        return [{"payload": {
            "extracted_items": [{"description": "Υπηρεσίες ψηφιοποίησης"}],
            "required_documents": [{"name": "Πιστοποιητικό ISO 27001"}],
            "guarantees": [{"kind": "participation", "percentage": 2.0, "amount_eur": 19480}],
            "killer_clauses": [{"severity": "warning", "description": "Ποινική ρήτρα 0,5%"}],
        }}]


class _Coll:
    def find(self, *a, **k):
        return _Cur()


class _DB:
    def __getitem__(self, name):
        return _Coll()


def test_tender_digest_builds_from_analyzer(monkeypatch):
    monkeypatch.setattr("backend.db.mongo.get_db", lambda: _DB())
    mg._DIGEST_CACHE.clear()
    digest = asyncio.run(mg._tender_digest(_tender()))
    assert "Αντικείμενο" in digest
    assert "ISO 27001" in digest
    assert "Εγγυήσεις" in digest
    assert "2.0%" in digest
    assert "Ποινική ρήτρα" in digest


def test_tender_digest_cached(monkeypatch):
    calls = {"n": 0}

    class BoomColl:
        def find(self, *a, **k):
            calls["n"] += 1
            raise RuntimeError("db down")

    class BoomDB:
        def __getitem__(self, name):
            raise RuntimeError("db down")

    mg._DIGEST_CACHE.clear()
    monkeypatch.setattr("backend.db.mongo.get_db", lambda: _DB())
    first = asyncio.run(mg._tender_digest(_tender()))
    assert first
    # Δεύτερη κλήση από cache — ακόμη κι αν το DB πέσει
    monkeypatch.setattr("backend.db.mongo.get_db", lambda: BoomDB())
    second = asyncio.run(mg._tender_digest(_tender()))
    assert second == first


def test_gate_prompt_includes_digest():
    product = CatalogProduct(user_id=PyObjectId(_UID), sku="SKU-1", name="Προϊόν")
    prompt = mg._build_user_prompt(
        product=product,
        tender=_tender(),
        breakdown=ScoreBreakdown(),
        tender_digest="Εγγυήσεις: participation 2%",
    )
    assert "ΣΥΝΟΨΗ ΑΝΑΛΥΣΗΣ" in prompt
    assert "participation 2%" in prompt
