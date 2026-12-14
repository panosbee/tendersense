"""Tests για τον global guard κόστους LLM (pure)."""
from __future__ import annotations

from backend.core.ai.llm_client import (
    _day_key,
    _should_block,
    budget_blocked,
    estimate_cost_eur,
)


def test_day_key_format() -> None:
    key = _day_key()
    assert len(key) == 10
    assert key[4] == "-" and key[7] == "-"


def test_should_block_thresholds() -> None:
    assert _should_block(10.0, 10.0) is True
    assert _should_block(9.99, 10.0) is False
    assert _should_block(5.0, 0.0) is False  # χωρίς budget δεν μπλοκάρει
    assert _should_block(100.0, 0.0) is False


def test_budget_not_blocked_initially() -> None:
    assert budget_blocked() is False


def test_estimate_cost_flash() -> None:
    cost = estimate_cost_eur("deepseek-flash", 1_000_000, 1_000_000)
    assert abs(cost - 1.38) < 0.02
    assert estimate_cost_eur("unknown-model", 1000, 1000) == 0.0
