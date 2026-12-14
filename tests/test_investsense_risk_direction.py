"""Tests: Risk Direction Engine (V2 §58) — deterministic rules."""
from __future__ import annotations

from backend.core.investsense.risk_direction import direction_from_evidence


def test_insufficient_when_no_data() -> None:
    out = direction_from_evidence({})
    assert out["level"] == "insufficient"
    assert out["flags"] == []


def test_insufficient_with_thin_data() -> None:
    out = direction_from_evidence({"awards_total": 2, "signals_count": 1})
    assert out["level"] == "insufficient"


def test_deep_loss_material() -> None:
    out = direction_from_evidence({
        "has_financials": True,
        "income": {"revenue": 1_720_864, "net_income": -29_466_430},
        "balance": {"equity": 131_902_718},
        "ratio_values": {"current_ratio": 1.31, "net_margin": -0.171,
                         "roe": -0.223},
    })
    assert out["level"] == "material_deterioration"
    assert any(x["code"] == "deep_loss" for x in out["flags"])


def test_sanctions_material() -> None:
    out = direction_from_evidence({
        "signals_count": 3,
        "sanctions": [{"name": "SANCTIONED ENTITY", "score": 95.0}],
    })
    assert out["level"] == "material_deterioration"
    assert any(x["code"] == "sanctions_hit" for x in out["flags"])


def test_healthy_improving() -> None:
    out = direction_from_evidence({
        "has_financials": True,
        "income": {"revenue": 1_000_000, "net_income": 120_000},
        "balance": {"equity": 800_000},
        "ratio_values": {"net_debt_ebitda": 1.2, "current_ratio": 1.8,
                         "net_margin": 0.12},
        "awards_total": 10, "awards_12m": 6, "awards_prev_12m": 3,
    })
    assert out["level"] == "improving"
    assert out["score"] >= 2


def test_leverage_and_liquidity_deteriorating() -> None:
    out = direction_from_evidence({
        "has_financials": True,
        "income": {"revenue": 5_000_000, "net_income": 100_000},
        "balance": {"equity": 1_000_000},
        "ratio_values": {"net_debt_ebitda": 5.2, "current_ratio": 0.85},
    })
    assert out["level"] == "deteriorating"


def test_awards_decline_flag() -> None:
    out = direction_from_evidence({
        "awards_total": 20, "awards_12m": 2, "awards_prev_12m": 8,
    })
    assert any(x["code"] == "awards_decline" for x in out["flags"])
    assert out["level"] == "deteriorating"


def test_negative_equity_material() -> None:
    out = direction_from_evidence({
        "has_financials": True,
        "income": {"revenue": 500_000, "net_income": 10_000},
        "balance": {"equity": -50_000},
        "ratio_values": {},
    })
    assert out["level"] == "material_deterioration"
