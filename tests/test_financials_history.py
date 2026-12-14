"""Tests: financials history series (pure)."""
from backend.core.investsense.financials_history import (
    compute_series,
)


def _row(year, rev=None, ebitda=None, net=None, debt=None, cash=None):
    return {"year": year, "revenue": rev, "ebitda": ebitda,
            "net_income": net, "total_debt": debt, "cash": cash}


def test_empty():
    out = compute_series([])
    assert out["series"] == [] and out["cagr"] is None
    assert out["span_years"] == 0


def test_margins_and_growth():
    out = compute_series([
        _row(2025, rev=1200, ebitda=240, net=120),
        _row(2024, rev=1000, ebitda=200, net=100),
    ])
    s = {r["year"]: r for r in out["series"]}
    assert s[2025]["ebitda_margin"] == 0.2
    assert s[2025]["net_margin"] == 0.1
    assert s[2025]["revenue_growth"] == 0.2
    assert s[2024]["revenue_growth"] is None


def test_cagr():
    out = compute_series([
        _row(2022, rev=1000),
        _row(2025, rev=1728),
    ])
    assert out["cagr"] == round(1.728 ** (1 / 3) - 1, 4)
    assert out["cagr"] == 0.2
    assert out["span_years"] == 4


def test_missing_revenue_keeps_none():
    out = compute_series([_row(2025, rev=None, ebitda=10)])
    s = out["series"][0]
    assert s["ebitda_margin"] is None
    assert s["revenue_growth"] is None


def test_zero_revenue_guards():
    out = compute_series([_row(2024, rev=0), _row(2025, rev=100)])
    s = {r["year"]: r for r in out["series"]}
    assert s[2024]["ebitda_margin"] is None
    assert s[2025]["revenue_growth"] is None


def test_sorted_ascending():
    out = compute_series([_row(2025, rev=3), _row(2023, rev=1),
                          _row(2024, rev=2)])
    assert out["years"] == [2023, 2024, 2025]


def test_negative_growth():
    out = compute_series([_row(2024, rev=1000), _row(2025, rev=800)])
    assert out["series"][1]["revenue_growth"] == -0.2


def test_debt_cash_preserved():
    out = compute_series([_row(2025, rev=100, debt=50, cash=20)])
    assert out["series"][0]["total_debt"] == 50
    assert out["series"][0]["cash"] == 20
