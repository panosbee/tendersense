"""Tests: Ontology Registry (pure — catalog + specs!)."""
from __future__ import annotations

from backend.core.investsense.registry import (OBJECT_TYPES,
                                               get_type_spec,
                                               registry_catalog)


def test_registry_catalog() -> None:
    cat = registry_catalog()
    assert len(cat) >= 10
    types = {c["type"] for c in cat}
    for must in ("Company", "Tender", "Award", "Decision"):
        assert must in types


def test_every_spec_complete() -> None:
    for t in OBJECT_TYPES:
        assert t["type"] and t["family"] and t["collection"]
        assert t["id"] and t["title"]
        for lk in t.get("links") or []:
            assert lk["type"] and lk["target"]
            assert get_type_spec(lk["target"]) is not None, lk


def test_company_spec() -> None:
    spec = get_type_spec("Company")
    assert spec["collection"] == "invest_companies"
    assert spec["id"] == "key"
    links = [lk["type"] for lk in spec["links"]]
    assert "AWARDED_TO" in links


def test_unknown_type_none() -> None:
    assert get_type_spec("Unicorn") is None
