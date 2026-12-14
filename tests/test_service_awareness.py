"""Tests — service-awareness: πάροχοι υπηρεσιών ΔΕΝ τιμωρούνται για
έλλειψη «προδιαγραφών προϊόντων»."""
from backend.core.product_knowledge.service import (
    _is_service_product,
    _knowledge_completeness,
    _profile_completeness_bonus,
)


def test_is_service_product_by_cpv_division():
    assert _is_service_product(["72224000"]) is True   # IT consulting
    assert _is_service_product(["79710000"]) is True   # security services
    assert _is_service_product(["33141100"]) is False  # γάντια
    assert _is_service_product(["48000000"]) is False  # software (προϊόν οριακά)
    assert _is_service_product([]) is True             # χωρίς CPV → service
    assert _is_service_product(None) is True


def test_service_completeness_no_docs_baseline():
    # Πάροχος υπηρεσιών ΧΩΡΙΣ έγγραφα: baseline 0.5, ΟΧΙ 0.0
    assert _knowledge_completeness([], [], service=True) == 0.5
    # Προϊόν χωρίς docs: 0.0 (πραγματικά ελλιπές KB)
    assert _knowledge_completeness([], [], service=False) == 0.0


def test_profile_bonus_fields():
    assert _profile_completeness_bonus(None) == 0.0
    full = {
        "staff_count": 10,
        "years_in_public_procurement": 5,
        "capacity_note": "συνεργείο",
        "financing_note": "ρευστότητα",
        "kad_codes": ["72"],
    }
    assert _profile_completeness_bonus(full) == 0.2  # cap
    partial = {"staff_count": 10, "kad_codes": ["72"]}
    assert _profile_completeness_bonus(partial) == 0.09


def test_service_completeness_with_profile():
    # 0.5 baseline + 0.2 bonus = 0.7 — και cap στο 1.0
    assert _knowledge_completeness([], [], service=True, profile_bonus=0.2) == 0.7
    assert _knowledge_completeness([], [], service=True, profile_bonus=0.9) == 1.0
    # Το bonus ΔΕΝ σώζει προϊόν χωρίς docs
    assert _knowledge_completeness([], [], service=False, profile_bonus=0.9) == 0.0
