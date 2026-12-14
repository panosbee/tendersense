"""Tests — financials guards (ΑΡΙΟΝΑ live bugs: 61369% coverage, year 2025)."""
from __future__ import annotations

from backend.core.investsense.financials import (
    MIN_INTEREST_EUR,
    _key_year,
    _num,
    compute_ratios,
    correct_year,
)


def test_num_rejects_semicolon_garbage():
    assert _num("61369,3%;;;;; -479%") is None
    assert _num("1.720.863,89") == 1720863.89
    assert _num(-47936.84) == -47936.84
    assert _num("") is None
    assert _num(None) is None


def test_correct_year_source_wins():
    st = {"year": 2025, "income": {}}
    out = correct_year(st, 2019)
    assert out["year"] == 2019
    assert out["year_extracted"] == 2025
    assert out["year_corrected"] is True
    # ίδιο έτος → καμία αλλαγή
    st2 = {"year": 2019}
    assert correct_year(st2, 2019) == {"year": 2019}
    # χωρίς LLM year → πηγή
    assert correct_year({}, 2019)["year"] == 2019


def test_key_year():
    assert _key_year("099731160:2019") == 2019
    assert _key_year("099731160:na") is None
    assert _key_year(None) is None


def test_fresh_cache_guard():
    from datetime import datetime, timedelta, timezone

    from backend.core.investsense.financials import _fresh

    now = datetime.now(timezone.utc)
    assert _fresh({"extracted_at": now}) is True
    assert _fresh({"extracted_at": now - timedelta(days=3)}) is True
    assert _fresh({"extracted_at": now - timedelta(days=8)}) is False
    # string ISO (όπως το γράφουμε στο doc)
    assert _fresh({"extracted_at": now.isoformat()}) is True
    assert _fresh({}) is False
    assert _fresh({"extracted_at": "garbage"}) is False


def test_interest_coverage_negative_semantics():
    # ΑΡΙΟΝΑ live: ebit -29.4M, τόκοι -47.9K → ΠΟΤΕ «+61369%»!
    st = {"income": {"ebit": -29_418_493.65,
                     "interest_expense": -47_936.84},
          "balance": {}, "cashflow": {}}
    r = compute_ratios(st)
    assert "interest_coverage" in r["ratios"]
    val = r["ratios"]["interest_coverage"]["value"]
    assert val < 0  # «δεν καλύπτει»
    assert abs(val - (-29_418_493.65 / 47_936.84)) < 0.01


def test_interest_coverage_tiny_interest_skipped():
    st = {"income": {"ebit": 100_000.0,
                     "interest_expense": -MIN_INTEREST_EUR / 2},
          "balance": {}, "cashflow": {}}
    r = compute_ratios(st)
    assert "interest_coverage" not in r["ratios"]
    assert "interest_coverage" in r["missing"]


def test_interest_coverage_normal():
    st = {"income": {"ebit": 50_000.0, "interest_expense": -10_000.0},
          "balance": {}, "cashflow": {}}
    r = compute_ratios(st)
    assert r["ratios"]["interest_coverage"]["value"] == 5.0
