"""Tests: quick match (divisions/score) + visible gate candidates."""
from backend.core.matching.quick_match import (
    QUICK_FLOOR,
    product_divisions,
    quick_score,
)
from backend.db.repositories.match_repo import _apply_visible_match_gate


def test_product_divisions_from_cpv():
    assert product_divisions(
        {"ai_generated_cpv": ["72230000", "72413000"]}) == {"72"}


def test_product_divisions_mixed():
    assert product_divisions(
        {"ai_generated_cpv": ["79411000"],
         "cpv_codes": ["72400000-4"]}) == {"79", "72"}


def test_product_divisions_empty():
    assert product_divisions({"ai_generated_cpv": []}) == set()


def test_quick_score_floor():
    assert quick_score(0.25, 0.0, None) >= QUICK_FLOOR


def test_quick_score_monotonic_cpv():
    low = quick_score(0.25, 0.0, 10)
    high = quick_score(1.0, 0.0, 10)
    assert high > low


def test_quick_score_capped_at_one():
    assert quick_score(1.0, 1.0, 0) <= 1.0


def test_visible_gate_includes_candidates():
    q = _apply_visible_match_gate({})
    assert "$and" in q
    clause = q["$and"][-1]
    assert {"gate_status": "candidate"} in clause["$or"]


def test_visible_gate_keeps_existing_and():
    q = _apply_visible_match_gate({"$and": [{"x": 1}]})
    assert len(q["$and"]) == 2
