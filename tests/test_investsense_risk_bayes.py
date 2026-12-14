"""Tests: Bayesian Risk Projection (pure — naive Bayes + Brier)."""
from __future__ import annotations

from backend.core.investsense.risk_bayes import (BASE_RATE, INDICATORS,
                                                 brier_score,
                                                 compute_probability,
                                                 prediction_outcome)


def test_prior_only_when_no_indicators() -> None:
    out = compute_probability({})
    assert abs(out["probability"] - BASE_RATE) < 0.001
    assert out["drivers"] == []


def test_deep_loss_and_negative_equity_raise_probability() -> None:
    base = compute_probability({})["probability"]
    out = compute_probability({"deep_loss": True, "negative_equity": True})
    assert out["probability"] > base * 5  # 3.5 * 6 = 21x odds
    codes = [d["code"] for d in out["drivers"]]
    assert codes[0] == "negative_equity"  # μεγαλύτερο log-odds πρώτο


def test_sanctions_dominates() -> None:
    out = compute_probability({"sanctions_hit": True, "no_recent_activity": True})
    assert out["drivers"][0]["code"] == "sanctions_hit"
    assert out["probability"] > 0.3


def test_coverage_and_missing() -> None:
    out = compute_probability(
        {"deep_loss": True},
        {"negative_equity", "high_leverage", "liquidity_gap"})
    assert out["coverage"] < 1.0
    assert "negative_equity" in out["missing"]
    assert len(INDICATORS) >= 8


def test_brier_and_outcome() -> None:
    assert brier_score(0.9, 1) == 0.01
    assert brier_score(0.1, 0) == 0.01
    assert brier_score(0.5, 1) == 0.25
    assert prediction_outcome("material_deterioration", set()) == 1
    assert prediction_outcome("stable", {"sanctions_hit"}) == 1
    assert prediction_outcome("stable", set()) == 0
