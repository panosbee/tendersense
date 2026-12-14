"""Tests για FundSense deadline notifications (pure)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.fundsense.notify import bucket_for, select_matches

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)


def _opp(sid, title, days, summary=None):
    return {
        "source_id": sid, "title": title, "summary": summary,
        "program": "Horizon Europe", "topic": None,
        "source_url": f"https://x/{sid}",
        "deadline": NOW + timedelta(days=days),
    }


def test_bucket_for_boundaries() -> None:
    assert bucket_for(14) == 14
    assert bucket_for(10) == 14
    assert bucket_for(7) == 7
    assert bucket_for(2) == 3
    assert bucket_for(15) is None
    assert bucket_for(0) == 3


def test_select_matches_requires_relevance_and_window() -> None:
    opportunities = [
        _opp("a", "Machine learning for antimicrobial resistance",
             10, "AI in healthcare"),
        _opp("b", "Machine learning for antimicrobial resistance",
             20, "AI in healthcare"),
        _opp("c", "Quantum computing platforms", 5, "qubits"),
    ]
    matches = select_matches(
        opportunities, ["machine learning", "antimicrobial"], now=NOW)
    assert [m["source_id"] for m in matches] == ["a"]
    assert matches[0]["days_left"] == 10
    assert matches[0]["bucket"] == 14


def test_select_matches_no_keywords_is_empty() -> None:
    assert select_matches([_opp("a", "x", 5)], [], now=NOW) == []


def test_select_matches_sorts_by_deadline() -> None:
    opportunities = [
        _opp("late", "AI health platform", 12, "machine learning models"),
        _opp("soon", "AI health platform", 3, "machine learning models"),
    ]
    matches = select_matches(opportunities, ["ai", "machine learning"],
                             now=NOW)
    assert [m["source_id"] for m in matches] == ["soon", "late"]
