"""Tests for rolling period completeness and production promotion."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.core.graph.rolling import is_complete, period_bounds, production_gate


def test_period_bounds():
    start, end = period_bounds("2026H2")
    assert start == datetime(2026, 7, 1, tzinfo=timezone.utc)
    assert end == datetime(2027, 1, 1, tzinfo=timezone.utc)


def test_partial_period_is_not_complete():
    assert not is_complete(
        "2026H2", datetime(2026, 10, 28, tzinfo=timezone.utc))
    assert is_complete(
        "2026H2", datetime(2026, 12, 28, tzinfo=timezone.utc))


def test_production_requires_complete_and_consecutive():
    history = [{"period": "2026H1", "passed": True}]
    gate = production_gate(
        history, current_period="2026H2",
        current_complete=False, current_passed=True)
    assert gate["passed"] is False
    assert "incomplete" in gate["reason"]

    gate2 = production_gate(
        history + [{"period": "2026H2", "passed": True}],
        current_period="2026H2", current_complete=True,
        current_passed=True)
    assert gate2["passed"] is True
