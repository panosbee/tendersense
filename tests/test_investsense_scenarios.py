"""Tests: Σενάρια (pure — math + deltas)."""
from __future__ import annotations

from backend.core.investsense.scenarios import (growth_math, loss_math,
                                                probability_delta)


def test_loss_math_with_revenue() -> None:
    out = loss_math(100_000_000, 20_000_000, 50_000_000)
    assert out["backlog_after_eur"] == 80_000_000
    assert out["impact_on_revenue_pct"] == 40.0


def test_loss_math_without_revenue() -> None:
    out = loss_math(50_000_000, 5_000_000, None)
    assert out["backlog_after_eur"] == 45_000_000
    assert out["impact_on_revenue_pct"] is None


def test_loss_math_never_negative() -> None:
    out = loss_math(10, 999, 100)
    assert out["backlog_after_eur"] == 0


def test_growth_math_labels() -> None:
    assert growth_math(300_000_000, 50_000_000)["capital_label"] \
        == "υψηλή ανάγκη εγγυητικών/κεφαλαίου κίνησης"  # 12x!
    assert growth_math(60_000_000, 50_000_000)["capital_label"] \
        == "αυξημένη ανάγκη χρηματοδότησης"  # 2.4x
    assert growth_math(20_000_000, 50_000_000)["capital_label"] \
        == "διαχειρίσιμη αύξηση"  # 0.8x
    assert growth_math(20_000_000, None)["capital_label"] is None


def test_probability_delta() -> None:
    out = probability_delta(0.08, 0.181)
    assert out["base_pct"] == 8.0
    assert out["stressed_pct"] == 18.1
    assert out["delta_pp"] == 10.1
