"""Tests: ΓΕΜΗ client — normalize, search, lookup, fail-safe (χωρίς API)."""
from __future__ import annotations

import asyncio

from backend.core.investsense import gemi


def test_normalize_full():
    doc = {
        "arGemi": "375501000", "afm": "094149709",
        "coNameEl": "SPACE HELLAS A.E.", "coTitlesEl": ["SPACE HELLAS"],
        "legalType": {"id": 1, "descr": "ΑΕ"},
        "status": {"id": 1, "descr": "Ενεργή", "isActive": True},
        "municipality": {"descr": "ΑΓ. ΠΑΡΑΣΚΕΥΗΣ"},
        "city": "ΑΓIA ΠΑΡΑΣΚΕΥΗ", "street": "ΜΕΣΟΓΕΙΩΝ",
        "streetNumber": "312", "zipCode": "15341",
        "url": "http://www.space.gr", "incorporationDate": "1988-01-01",
        "capital": [{"capitalStock": 1000000.0, "currency": "EUR"}],
        "activities": [{"activity": {"id": "62.01"}}],
        "persons": [{"personName": "ΔΗΜΗΤΡΗΣ Χ", "role": "ΔΣ",
                     "percentage": "5%"}],
    }
    out = gemi.normalize_company(doc)
    assert out["ar_gemi"] == "375501000"
    assert out["afm"] == "094149709"
    assert out["is_active"] is True
    assert out["capital_eur"] == 1000000.0
    assert out["kad"] == ["62.01"]
    assert out["address"] == "ΜΕΣΟΓΕΙΩΝ 312"
    assert out["persons"][0]["role"] == "ΔΣ"


def test_normalize_empty_safe():
    out = gemi.normalize_company({})
    assert out["ar_gemi"] == ""
    assert out["name"] is None
    assert out["kad"] == []


def test_search_requires_criteria():
    assert asyncio.run(gemi.search_companies()) == []


def test_search_parses_results(monkeypatch):
    seen: dict = {}

    async def fake_get(path, params=None):
        seen["path"] = path
        seen["params"] = params
        return {"searchResults": [{"afm": "094149709",
                                   "arGemi": "375501000"}]}

    monkeypatch.setattr(gemi, "_get", fake_get)
    results = asyncio.run(gemi.search_companies(afm="094149709", limit=5))
    assert seen["path"] == "/companies"
    assert seen["params"]["resultsSize"] == 5
    assert results[0]["arGemi"] == "375501000"


def test_get_by_afm_full_flow(monkeypatch):
    async def fake_get(path, params=None):
        if path == "/companies":
            return {"searchResults": [{"afm": "094149709",
                                       "arGemi": "375501000"}]}
        if path == "/companies/375501000":
            return {"arGemi": "375501000", "afm": "094149709",
                    "coNameEl": "SPACE HELLAS"}
        return None

    monkeypatch.setattr(gemi, "_get", fake_get)
    doc = asyncio.run(gemi.get_company_by_afm("094149709"))
    assert doc["coNameEl"] == "SPACE HELLAS"
    # ΑΦΜ που δεν ταιριάζει → None
    assert asyncio.run(gemi.get_company_by_afm("999999999")) is None


def test_fail_safe(monkeypatch):
    async def boom(path, params=None):
        raise RuntimeError("api down")

    monkeypatch.setattr(gemi, "_get", boom)
    assert asyncio.run(gemi.get_company("1")) is None
    assert asyncio.run(gemi.get_company_by_afm("094149709")) is None
