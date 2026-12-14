"""Tests: 📊 Comparables + 🎯 Exit Readiness (pure, χωρίς DB/δίκτυο)."""
from __future__ import annotations

from backend.core.investsense import comparables as c
from backend.core.investsense import exit_readiness as e


def test_size_similarity():
    assert c.size_similarity(100.0, 100.0) == 1.0
    assert c.size_similarity(100.0, 400.0) == 0.0
    assert 0 < c.size_similarity(100.0, 200.0) < 1
    assert c.size_similarity(0, 100) == 0.0


def test_similarity_cpv_and_size():
    base = {"cpv2": "72", "decayed_eur": 1000.0, "growth_pct": 10.0}
    same = {"cpv2": "72", "decayed_eur": 1000.0, "growth_pct": 10.0}
    diff = {"cpv2": "45", "decayed_eur": 4000.0, "growth_pct": -40.0}
    assert c.similarity_score(base, same) > 0.99
    assert c.similarity_score(base, diff) < 0.2


def test_multiples_summary():
    rows = [
        {"ev_ebitda": 6.0, "ev_revenue": 1.2, "pe": 10.0},
        {"ev_ebitda": 8.0, "ev_revenue": 1.6, "pe": 12.0},
        {"ev_ebitda": None, "ev_revenue": None, "pe": None},
    ]
    m = c.multiples_summary(rows)
    assert m["ev_ebitda"]["n"] == 2
    assert m["ev_ebitda"]["median"] == 7.0
    assert m["pe"]["median"] == 11.0


def test_company_metrics_multiples():
    row = {"vat": "1", "name": "X", "cpv2_name": "IT", "decayed_eur": 100.0}
    fin = {"year": 2024, "statements": {
        "income": {"revenue": 1000.0, "ebitda": 100.0, "net_income": 50.0},
        "balance": {"total_debt": 300.0, "cash": 100.0}}}
    m = c.company_metrics(row, fin, market_cap=5000.0)
    # EV = 5000 + (300-100) = 5200
    assert m["ev_ebitda"] == 52.0
    assert m["ev_revenue"] == 5.2
    assert m["pe"] == 100.0
    assert m["ebitda_margin_pct"] == 10.0
    m2 = c.company_metrics(row, fin, market_cap=None)
    assert "ev_ebitda" not in m2


def test_exit_scores():
    assert e.score_scale(500_000) == 20.0
    assert e.score_scale(100_000_000) == 100.0
    assert e.score_scale(None) is None
    assert e.score_growth(0) == 50.0
    assert e.score_growth(30) == 100.0
    assert e.score_growth(-100) == 0.0
    assert e.score_public_dependence(10) == 100.0
    assert e.score_public_dependence(95) == 20.0
    assert e.score_concentration(25) == 100.0
    assert e.score_concentration(2) == 30.0
    assert e.score_transparency(has_financials=True, revenue=True,
                                sanctions_hit=False, listed=True) == 100.0


def test_exit_weighted_and_missing():
    factors = [
        {"code": "scale", "score": 80, "label": "s"},
        {"code": "growth", "score": None, "label": "g"},
        {"code": "public_dependence", "score": 100, "label": "p"},
        {"code": "concentration", "score": 80, "label": "c"},
        {"code": "transparency", "score": 100, "label": "t"},
        {"code": "market", "score": 70, "label": "m"},
    ]
    out = e.compute_exit_score(factors)
    assert out["score"] is not None
    assert "growth" in out["missing_factors"]
    assert out["coverage"] < 1.0
    # custom weights: όλα στο scale
    out2 = e.compute_exit_score(
        factors, {"scale": 1, "growth": 0, "public_dependence": 0,
                  "concentration": 0, "transparency": 0, "market": 0})
    assert out2["score"] == 80.0


def test_exit_band_and_improvements():
    factors = [{"code": "scale", "score": 20, "label": "s",
                "action": "δημοσίευσε"}]
    out = e.compute_exit_score(factors)
    assert out["band"] == "D"
    assert out["improvements"][0]["action"] == "δημοσίευσε"
