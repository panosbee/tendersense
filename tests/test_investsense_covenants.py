"""Tests: Covenants (Phase C) — status + stress (pure)."""
from __future__ import annotations

from backend.core.investsense.covenants import (covenant_status,
                                                ratio_value,
                                                stress_net_debt_ebitda)


def test_covenant_status_max() -> None:
    assert covenant_status(3.5, 4.0, "max") == "ok"
    assert covenant_status(3.85, 4.0, "max") == "at_risk"   # headroom <10%
    assert covenant_status(4.2, 4.0, "max") == "breach"
    assert covenant_status(None, 4.0, "max") == "no_data"


def test_covenant_status_min() -> None:
    assert covenant_status(2.5, 2.0, "min") == "ok"
    assert covenant_status(2.05, 2.0, "min") == "at_risk"
    assert covenant_status(1.5, 2.0, "min") == "breach"


def test_ratio_value_from_financials() -> None:
    fin = {"ratios": {"net_debt_ebitda": {"value": 3.85},
                      "current_ratio": {"value": 1.31}}}
    assert ratio_value(fin, "net_debt_ebitda") == 3.85
    assert ratio_value(fin, "roe") is None


def test_stress_net_debt_ebitda() -> None:
    fin = {"statements": {
        "income": {"ebitda": 1_000_000.0},
        "balance": {"total_debt": 5_000_000.0, "cash": 1_000_000.0}}}
    s = stress_net_debt_ebitda(fin, ebitda_delta=-0.20)
    assert s is not None
    # net_debt 4M / (1M*0.8=800k) = 5.0x
    assert s["net_debt_ebitda"] == 5.0
    assert stress_net_debt_ebitda({"statements": {}}, ) is None
    assert stress_net_debt_ebitda(
        {"statements": {"income": {"ebitda": -5.0},
                        "balance": {"total_debt": 100.0, "cash": 0.0}}}) is None
