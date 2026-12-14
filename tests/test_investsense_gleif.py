"""Tests: GLEIF — νομική ταυτότητα & ownership (parsing + flows)."""
from __future__ import annotations

from backend.core.investsense import gleif


def test_extract_record() -> None:
    rec = {"id": "LEI123", "attributes": {"entity": {
        "legalName": {"name": "X A.E."}, "status": "ACTIVE",
        "registeredAs": "B162523", "registeredAt": {"id": "RA000432"},
        "legalAddress": {"city": "Athens", "country": "GR"},
        "legalForm": {"id": "5GGB"}}}}
    out = gleif.extract_record(rec)
    assert out["lei"] == "LEI123"
    assert out["name"] == "X A.E."
    assert out["gemi"] == "B162523"
    assert out["city"] == "Athens"
    assert out["country"] == "GR"


async def test_company_identity_single(monkeypatch) -> None:
    one = {"lei": "L1", "name": "MYTILINEOS", "status": "ACTIVE", "city": "Marousi",
           "country": "GR", "jurisdiction": None, "gemi": None, "ra": None,
           "legal_form": None}

    async def fake_search(name, *, limit=10):
        return [one]

    async def fake_parents(lei):
        return {"direct_parent": None, "ultimate_parent": None,
                "direct_parent_exception": None,
                "ultimate_parent_exception": None}

    monkeypatch.setattr(gleif, "search_names", fake_search)
    monkeypatch.setattr(gleif, "parents", fake_parents)
    out = await gleif.company_identity("MYTILINEOS")
    assert out["found"] is True
    assert out["matched_by"] == "single"
    assert out["entity"]["lei"] == "L1"
    assert "record" in out["record_url"]


async def test_company_identity_not_found(monkeypatch) -> None:
    async def empty(name, *, limit=10):
        return []

    monkeypatch.setattr(gleif, "search_names", empty)
    out = await gleif.company_identity("ΑΝΥΠΑΡΚΤΗ ΕΤΑΙΡΕΙΑ ΧΨΩ")
    assert out["found"] is False
    assert "LEI" in out["reason"]


async def test_parents_404_is_none(monkeypatch) -> None:
    async def none_get(path, params=None):
        return None  # 404 → None

    monkeypatch.setattr(gleif, "_get", none_get)
    out = await gleif.parents("L1")
    assert out["direct_parent"] is None and out["ultimate_parent"] is None
    assert out["direct_parent_exception"] is None
    assert out["ultimate_parent_exception"] is None


async def test_parents_reporting_exception_natural_persons(monkeypatch) -> None:
    """GLEIF: reporting-exception αντί related = φυσικά πρόσωπα (ΟΧΙ κενό!)."""

    async def fake_get(path, params=None):
        if path == "/lei-records/L1":
            return {"data": {"relationships": {
                "direct-parent": {"links": {"reporting-exception":
                    "https://x/direct-parent-reporting-exception"}},
                "ultimate-parent": {"links": {"related":
                    "https://x/ultimate-parent"}}}}}
        if path.endswith("/direct-parent-reporting-exception"):
            return {"data": {"attributes": {
                "category": "DIRECT_ACCOUNTING_CONSOLIDATION_PARENT",
                "reason": "NATURAL_PERSONS"}}}
        if path.endswith("/ultimate-parent"):
            return {"data": {"id": "L2", "attributes": {"entity": {
                "legalName": {"name": "PARENT AE"},
                "status": "ACTIVE"}}}}
        return None

    monkeypatch.setattr(gleif, "_get", fake_get)
    out = await gleif.parents("L1")
    assert out["direct_parent_exception"]["reason"] == "NATURAL_PERSONS"
    assert out["ultimate_parent"]["name"] == "PARENT AE"


async def test_isins(monkeypatch) -> None:
    async def fake_get(path, params=None):
        return {"data": [{"attributes": {"isin": "GRS320313000"}}]}

    monkeypatch.setattr(gleif, "_get", fake_get)
    assert await gleif.isins("L1") == ["GRS320313000"]
