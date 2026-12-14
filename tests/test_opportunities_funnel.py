"""Tests για το funnel προτεραιοποίησης των opportunity agents."""
from __future__ import annotations

from backend.core.opportunities.service import _low_coverage_skip


def test_zero_coverage_is_skipped() -> None:
    assert _low_coverage_skip({"payload": {"coverage_score": 0.0}}) is True


def test_partial_coverage_is_not_skipped() -> None:
    assert _low_coverage_skip({"payload": {"coverage_score": 0.12}}) is False
    assert _low_coverage_skip({"payload": {"coverage_score": 0.5}}) is False


def test_judge_fallback_never_skips() -> None:
    """Fallback judge = πιθανό σφάλμα κρίσης, όχι πραγματικό μηδέν."""
    assert _low_coverage_skip(
        {"payload": {"coverage_score": 0.0, "judge_fallback": True}}) is False


def test_no_match_skip_takes_precedence() -> None:
    assert _low_coverage_skip({"skipped": True, "payload": {}}) is False


def test_missing_coverage_never_skips() -> None:
    assert _low_coverage_skip({"payload": {}}) is False
    assert _low_coverage_skip({}) is False


def test_threshold_boundary_strict_less() -> None:
    # default threshold 0.05 — ακριβώς στο όριο ΔΕΝ κάνει skip
    assert _low_coverage_skip({"payload": {"coverage_score": 0.05}}) is False
    assert _low_coverage_skip({"payload": {"coverage_score": 0.049}}) is True
