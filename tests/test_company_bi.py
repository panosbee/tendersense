"""Tests για Company BI aggregations (pure functions)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bson import ObjectId

from backend.core.company_bi.service import (
    DEFAULT_SUBMIT_PRIOR,
    DEFAULT_WIN_PRIOR,
    funnel,
    matcher_fit,
    median_response_days,
    monthly_trend,
    pipeline,
)

NOW = datetime(2026, 9, 25, tzinfo=timezone.utc)


def _m(status: str, **extra):
    return {"user_status": status, **extra}


def test_funnel_counts_and_rates() -> None:
    matches = [
        _m("new"), _m("new"), _m("dismissed"),
        _m("interested"), _m("drafted"), _m("submitted"),
        _m("won"), _m("won"), _m("lost"),
    ]
    f = funnel(matches)
    assert f["total"] == 9
    assert f["engaged"] == 6          # interested, drafted, submitted, 2 won, lost
    assert f["submitted"] == 4        # submitted + 2 won + lost
    assert f["won"] == 2
    assert f["lost"] == 1
    assert f["decided"] == 3
    assert f["interest_rate"] == round(6 / 9, 3)
    assert f["win_rate"] == round(2 / 3, 3)


def test_funnel_empty() -> None:
    f = funnel([])
    assert f["total"] == 0
    assert f["interest_rate"] is None
    assert f["win_rate"] is None


def test_matcher_fit_scores_and_agreement() -> None:
    matches = [
        _m("interested", score=0.9, ai_gate_decision="compatible"),
        _m("won", score=0.8, ai_gate_decision="compatible"),
        _m("dismissed", score=0.4, ai_gate_decision="incompatible"),
        _m("lost", score=0.6, ai_gate_decision="compatible"),  # διαφωνία
        _m("new", score=0.5, ai_gate_decision="compatible"),   # δεν μετράει
    ]
    fit = matcher_fit(matches)
    assert fit["avg_score_engaged"] == round((0.9 + 0.8) / 2, 3)
    assert fit["avg_score_dismissed"] == round((0.4 + 0.6) / 2, 3)
    assert fit["basis"] == 4
    assert fit["gate_agreement"] == 0.75


def test_median_response_days() -> None:
    matches = [
        _m("interested", created_at=NOW - timedelta(days=10),
           user_feedback_at=NOW - timedelta(days=8)),
        _m("dismissed", created_at=NOW - timedelta(days=6),
           user_feedback_at=NOW - timedelta(days=4)),
        _m("won", created_at=NOW - timedelta(days=20),
           user_feedback_at=NOW - timedelta(days=19)),
        _m("new", created_at=NOW - timedelta(days=3)),  # χωρίς feedback
    ]
    assert median_response_days(matches) == 2.0


def test_monthly_trend_fills_buckets() -> None:
    matches = [
        _m("interested", created_at=datetime(2026, 9, 1, tzinfo=timezone.utc)),
        _m("won", created_at=datetime(2026, 9, 10, tzinfo=timezone.utc)),
        _m("new", created_at=datetime(2026, 7, 5, tzinfo=timezone.utc)),
    ]
    trend = monthly_trend(matches, months=3, now=NOW)
    assert [t["month"] for t in trend] == ["2026-07", "2026-08", "2026-09"]
    assert trend[0]["total"] == 1
    assert trend[1]["total"] == 0
    assert trend[2]["total"] == 2
    assert trend[2]["engaged"] == 2
    assert trend[2]["won"] == 1


def test_pipeline_uses_priors_when_small_basis() -> None:
    tid = ObjectId()
    matches = [
        _m("interested", tender_id=tid, tender_title="Έργο", score=0.8),
        _m("new", tender_id=ObjectId()),
    ]
    p = pipeline(matches, {str(tid): 100_000.0})
    assert p["basis"] == "prior"
    assert p["submit_probability"] == DEFAULT_SUBMIT_PRIOR
    assert p["win_probability"] == DEFAULT_WIN_PRIOR
    assert p["open_count"] == 1
    assert p["expected_value_eur"] == round(100_000 * DEFAULT_SUBMIT_PRIOR * DEFAULT_WIN_PRIOR)


def test_pipeline_learns_from_history() -> None:
    tid = ObjectId()
    matches = [_m("interested", tender_id=tid)]
    # 12 engaged, 6 submitted, 6 decided με 3 νίκες → submit=0.5, win=0.5
    for _ in range(5):
        matches.append(_m("drafted"))
    for _ in range(6):
        matches.append(_m("submitted"))
    for _ in range(3):
        matches.append(_m("won"))
    for _ in range(3):
        matches.append(_m("lost"))
    p = pipeline(matches, {str(tid): 10_000.0})
    assert p["basis"] == "history"
    assert p["submit_probability"] == round(12 / 18, 3)
    # only 6 decided (< MIN_BASIS) → win κρατάει prior
    assert p["win_probability"] == DEFAULT_WIN_PRIOR
    assert p["expected_value_eur"] == round(10_000 * round(12 / 18, 3) * DEFAULT_WIN_PRIOR)


def test_pipeline_ignores_non_open_statuses() -> None:
    matches = [_m("submitted"), _m("won"), _m("lost"), _m("dismissed"), _m("new")]
    p = pipeline(matches, {})
    assert p["open_count"] == 0
    assert p["expected_value_eur"] == 0
