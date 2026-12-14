"""Tests: FundSense outcome & ROI analytics (pure)."""
from datetime import datetime, timedelta, timezone

from backend.core.fundsense.outcome_analytics import build_analytics

NOW = datetime(2026, 10, 19, tzinfo=timezone.utc)


def _state(sid, state, *, amount=None, created=None, updated=None):
    doc = {"source_id": sid, "state": state,
           "updated_at": updated or NOW - timedelta(days=10)}
    if amount is not None:
        doc["awarded_eur"] = amount
    if created:
        doc["created_at"] = created
    return doc


OPPS = {
    "a": {"program": "Horizon", "budget_eur": 2_000_000},
    "b": {"program": "Horizon", "budget_eur": 1_000_000},
    "c": {"program": "ELIDEK", "budget_eur": 300_000},
    "d": {"program": "ELIDEK"},
}


def test_empty_abstains():
    out = build_analytics([], {}, now=NOW)
    assert out["funnel"]["decided"] == 0
    assert out["won_rate"] is None
    assert out["won_eur"] == 0.0
    assert out["median_cycle_days"] is None


def test_funnel_counts():
    out = build_analytics([
        _state("a", "saved"), _state("b", "applied"),
        _state("c", "won"), _state("d", "lost"),
    ], OPPS, now=NOW)
    assert out["funnel"] == {
        "saved": 1, "applied": 3, "won": 1, "lost": 1, "decided": 2,
        "applied_rate": 0.75,
    }


def test_won_rate_requires_three_decisions():
    two = build_analytics([_state("c", "won"), _state("d", "lost")],
                          OPPS, now=NOW)
    assert two["won_rate"] is None
    three = build_analytics([_state("c", "won"), _state("d", "lost"),
                             _state("a", "won")], OPPS, now=NOW)
    assert three["won_rate"] == 0.667


def test_amounts_and_median():
    out = build_analytics([
        _state("a", "won", amount=2_000_000),
        _state("b", "won", amount=1_000_000),
    ], OPPS, now=NOW)
    assert out["won_eur"] == 3_000_000
    assert out["won_n_with_amount"] == 2
    assert out["median_won_eur"] == 1_500_000


def test_pipeline_sums_applied_budgets():
    out = build_analytics(
        [_state("a", "applied"), _state("c", "applied")],
        OPPS, now=NOW)
    assert out["pipeline_eur"] == 2_300_000
    assert out["pipeline_n"] == 2


def test_by_program_honest_small_n():
    out = build_analytics([
        _state("a", "won"), _state("b", "lost"),
        _state("c", "won"), _state("d", "won"),
    ], OPPS, now=NOW)
    programs = {p["program"]: p for p in out["programs"]}
    assert programs["Horizon"]["decided"] == 2
    assert programs["Horizon"]["won_rate"] is None  # <3
    assert programs["ELIDEK"]["decided"] == 2
    assert programs["ELIDEK"]["won_rate"] is None


def test_median_cycle_days():
    created = NOW - timedelta(days=40)
    out = build_analytics([
        _state("a", "won", created=created, updated=NOW),
        _state("b", "won", created=NOW - timedelta(days=20),
               updated=NOW),
    ], OPPS, now=NOW)
    assert out["median_cycle_days"] in (20.0, 40.0, 30.0)


def test_old_rows_filtered_by_days():
    old = _state("a", "won", amount=5_000_000,
                 updated=NOW - timedelta(days=800))
    out = build_analytics([old], OPPS, days=365, now=NOW)
    assert out["won_eur"] == 0.0
    assert out["funnel"]["won"] == 0


def test_feedback_rows_ignored():
    out = build_analytics(
        [{"kind": "feedback", "source_id": None, "state": "thumbs_up"}],
        OPPS, now=NOW)
    assert out["funnel"]["decided"] == 0


def test_notes_present():
    out = build_analytics([], OPPS, now=NOW)
    assert len(out["notes"]) >= 3
    assert any("ROI" in n for n in out["notes"])
