"""Tests: Contract Backlog (V2 §26) — deterministic levels."""
from __future__ import annotations

from backend.core.investsense.backlog import backlog_level


def test_high_backlog() -> None:
    out = backlog_level(10_000_000, 2_000_000)
    assert out["level"] == "high"
    assert out["ratio"] == 5.0


def test_normal_backlog() -> None:
    out = backlog_level(1_500_000, 2_000_000)
    assert out["level"] == "normal"


def test_unknown_without_revenue() -> None:
    out = backlog_level(5_000_000, None)
    assert out["level"] == "unknown"
    assert out["ratio"] is None


def test_elevated_backlog() -> None:
    out = backlog_level(5_000_000, 2_000_000)
    assert out["level"] == "elevated"
