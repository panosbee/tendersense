"""Tests — classify_kind (Φ2.2 service vs product)."""
from __future__ import annotations

from backend.core.catalog_kind import classify_kind


def test_cpv_service_division():
    assert classify_kind(name="Κάτι", cpv_codes=["72000000"]) == "service"
    assert classify_kind(name="Κάτι", cpv_codes=["50312000"]) == "service"


def test_cpv_product_division():
    assert classify_kind(name="Κάτι", cpv_codes=["33140000"]) == "product"
    assert classify_kind(name="Κάτι", cpv_codes=["30200000"]) == "product"


def test_mixed_cpv_is_product_conservative():
    assert classify_kind(name="Πακέτο", cpv_codes=["72000000", "33140000"]) == "product"


def test_name_service_markers():
    assert classify_kind(name="ΥΠΗΡΕΣΙΕΣ ΤΕΧΝΙΚΗΣ ΥΠΟΣΤΗΡΙΞΗΣ ΕΞΕΙΔΙΚΕΥΜΕΝΟΥ ΛΟΓΙΣΜΙΚΟΥ") == "service"
    assert classify_kind(name="Συντήρηση μηχανογραφικών εφαρμογών") == "service"
    assert classify_kind(name="Παροχή υπηρεσιών ψηφιοποίησης") == "service"


def test_name_product_default():
    assert classify_kind(name="Cisco Catalyst 9300 48-Port Switch") == "product"
    assert classify_kind(name="", category=None) == "product"
