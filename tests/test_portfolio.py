"""Tests για portfolio aggregation (Company BI D1)."""
from __future__ import annotations

from backend.core.company_bi.snapshots import aggregate_portfolio


def test_aggregate_portfolio_totals_and_exposures() -> None:
    entries = [
        {"value_eur": 1000, "expected_eur": 300, "expected_gross_eur": 66,
         "sector": "Πληροφορική", "buyer": "Δήμος Α", "region": "Αττική"},
        {"value_eur": 500, "expected_eur": 100, "expected_gross_eur": 22,
         "sector": "Πληροφορική", "buyer": "Δήμος Β", "region": "Κρήτη"},
        {"expected_eur": 50, "expected_gross_eur": 11,
         "sector": "Άλλο", "buyer": "Δήμος Α"},
    ]
    out = aggregate_portfolio(entries)
    assert out["open_count"] == 3
    assert out["pipeline_value_eur"] == 1500
    assert out["expected_eur"] == 450
    assert out["expected_gross_eur"] == 99
    assert out["sector_exposure"][0]["name"] == "Πληροφορική"
    assert out["sector_exposure"][0]["share"] == round(1500 / 1550, 3)
    assert out["buyer_exposure"][0]["name"] == "Δήμος Α"
    assert out["region_exposure"][0]["name"] == "Αττική"


def test_aggregate_portfolio_empty() -> None:
    out = aggregate_portfolio([])
    assert out["open_count"] == 0
    assert out["expected_gross_eur"] is None
    assert out["sector_exposure"] == []
