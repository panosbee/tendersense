"""Το ελληνικό stemming βελτιώνει το deterministic keyword_score (engine)."""
from __future__ import annotations

from rapidfuzz import fuzz

from backend.core.matching.engine import keyword_score
from backend.models.base import PyObjectId
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender


def _product(name: str) -> CatalogProduct:
    return CatalogProduct(
        user_id=PyObjectId("507f1f77bcf86cd799439011"),
        sku="T-1",
        name=name,
    )


def _tender(title: str, description: str = "") -> Tender:
    return Tender(
        source="isupplies",
        source_id="test-1",
        authority_name="Φορέας",
        title=title,
        description=description,
        status="active",
    )


def test_fuzzy_alone_would_miss_the_pair():
    # «υπηρεσιες» vs «υπηρεσιων»: partial_ratio 87.5 < 88 → χάνεται χωρίς stem
    assert fuzz.partial_ratio("υπηρεσιες", "υπηρεσιων") < 88
    assert fuzz.partial_ratio("εκτυπωτης", "εκτυπωτων") < 88


def test_morphology_matches_across_cases():
    product = _product("Υπηρεσίες συντήρησης δικτύου")
    tender = _tender(
        "Συντήρηση δικτύου και τηλεπικοινωνιών",
        "Παροχή υπηρεσιών υποστήριξης",
    )
    score, matched = keyword_score(product, tender)
    assert score > 0
    assert matched


def test_consumables_across_cases():
    product = _product("Ανταλλακτικά εκτυπωτών HP")
    tender = _tender(
        "Προμήθεια αναλωσίμων και ανταλλακτικών εκτυπωτών",
        "Μελάνια και drum units για εκτυπωτές",
    )
    score, matched = keyword_score(product, tender)
    assert score > 0
    joined = " ".join(matched)
    assert "εκτυπωτ" in joined
