"""Tests: Factor-based risk (pure — stress impact!)."""
from __future__ import annotations

from backend.core.investsense.factors import stress_impact


def test_energy_impact_is_share_times_shock() -> None:
    out = stress_impact({"energy": 0.35}, {"energy": 0.4})
    assert len(out) == 1
    assert out[0]["impact"] == 0.14  # 35% share × +40% = +14% κόστους!
    assert out[0]["severity"] == "high"
    assert out[0]["direction"] == "αρνητικό"


def test_government_shock_negative_is_negative() -> None:
    out = stress_impact({"government": 0.5}, {"government": -0.2})
    assert out[0]["impact"] == -0.1  # -10% έσοδα!
    assert out[0]["direction"] == "θετικό"  # λιγότερη έκθεση = θετικό!


def test_rates_bps_math() -> None:
    out = stress_impact({"rates": 0.8}, {"rates": 150})
    assert out[0]["impact"] == 0.012  # 0.8 × 150/10000!
    assert out[0]["severity"] == "low"


def test_missing_exposure_skipped() -> None:
    out = stress_impact({"energy": 0.2}, {"government": -0.2, "energy": 0.4})
    assert len(out) == 1  # το government δεν υπάρχει → skip (honest!)


def test_sorted_by_absolute_impact() -> None:
    out = stress_impact({"energy": 0.35, "government": 0.2},
                        {"energy": 0.4, "government": -0.2})
    assert out[0]["factor"] == "energy"  # 0.14 > 0.04!
