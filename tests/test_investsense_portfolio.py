"""Tests: Portfolio + Case (pure — scoring + stages!)."""
from __future__ import annotations

from backend.core.investsense.case import stage_summary
from backend.core.investsense.portfolio import score_item


def test_score_closer_is_higher() -> None:
    near = score_item(100_000, 1.0, 1)
    far = score_item(100_000, 11.0, 1)
    assert near["score"] > far["score"]


def test_score_value_scales() -> None:
    big = score_item(1_000_000, 3.0, 1)
    small = score_item(100_000, 3.0, 1)
    assert big["score"] > small["score"]


def test_concentration_penalty() -> None:
    d1 = score_item(100_000, 3.0, 1)
    d4 = score_item(100_000, 3.0, 4)
    assert d4["score"] < d1["score"]
    assert d4["concentration_penalty"] == 0.3  # capped!


def test_missing_values_safe() -> None:
    out = score_item(None, None, 1)
    assert out["score"] >= 0
    assert any("άγνωστο" in r for r in out["reasons"])


def test_stage_summary() -> None:
    out = stage_summary([{"current_stage": "tendered"},
                         {"current_stage": "tendered"},
                         {"current_stage": "included"}, {}])
    assert out == {"tendered": 2, "included": 1, "unknown": 1}
