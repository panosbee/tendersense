"""Tests: Entity unification (pure — coverage report!)."""
from __future__ import annotations

from backend.core.investsense.entity import coverage_report


def test_coverage_full() -> None:
    out = coverage_report({"a": {"x": 1}, "b": [1], "c": "ok"})
    assert out["score"] == 1.0
    assert out["missing"] == []


def test_coverage_with_missing() -> None:
    out = coverage_report({"a": 1, "b": None, "c": {}, "d": []})
    assert out["score"] == 0.25
    assert out["missing"] == ["b", "c", "d"]
    assert out["available"] == ["a"]


def test_coverage_empty_safe() -> None:
    out = coverage_report({})
    assert out["score"] == 0.0
