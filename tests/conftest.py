"""Shared fixtures for the TenderSense test suite (unit level — no DB)."""
from __future__ import annotations

import pytest

from backend.models.base import PyObjectId
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender, TenderItem


@pytest.fixture
def product() -> CatalogProduct:
    return CatalogProduct(
        user_id=PyObjectId("507f1f77bcf86cd799439011"),
        sku="NET-9300-48P",
        name="Cisco Catalyst 9300 48-Port Switch",
        category="Δικτυακός εξοπλισμός",
        manufacturer="Cisco",
        description="Managed L3 switch 48 θυρών με PoE",
        ai_generated_synonyms=[
            "μεταγωγέας L3",
            "managed switch",
            "stackable switch",
            "Cisco",
        ],
        ai_generated_cpv=["32420000-3"],
        ai_generated_keywords=["switch", "cisco", "network"],
    )


@pytest.fixture
def tender() -> Tender:
    return Tender(
        source="isupplies",
        source_id="isupplies:pagni:12345",
        authority_name="Πανεπιστημιακό Νοσοκομείο Ηρακλείου",
        title="Προμήθεια μεταγωγέων δικτύου Cisco",
        description="Προμήθεια managed switches L3 για το δίκτυο του νοσοκομείου",
        cpv_codes=["32420000-3"],
        items=[
            TenderItem(description="Μεταγωγέας 48 θυρών PoE", quantity=10, unit="τεμ"),
        ],
        status="active",
        estimated_value_eur=45_000,
    )


@pytest.fixture
def medical_tender() -> Tender:
    return Tender(
        source="diavgeia",
        source_id="ADA-2026-001",
        authority_name="ΓΝ Αττικόν",
        title="Προμήθεια συστημάτων συνεχούς καταγραφής γλυκόζης",
        description="Συστήματα CGM για διαβητικούς ασθενείς",
        cpv_codes=["33100000-1"],
        items=[TenderItem(description="Αισθητήρες CGM", quantity=500, unit="τεμ")],
        status="active",
    )
