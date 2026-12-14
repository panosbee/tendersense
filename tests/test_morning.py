"""Tests: «Το Πρωί μου» — value delivered + helpers (pure)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.api.morning import _fmt_money, _short, value_summary


def test_fmt_money() -> None:
    assert _fmt_money(1234567.0) == "1.234.567€"
    assert _fmt_money(0) == "—"
    assert _fmt_money(None) == "—"
    assert _fmt_money(-5) == "—"


def test_short() -> None:
    assert _short("abc") == "abc"
    assert _short("x" * 200).endswith("…")
    assert len(_short("x" * 200)) == 88  # limit 90 → 87 + «…»


def test_value_summary_window_and_won() -> None:
    now = datetime(2026, 10, 5, tzinfo=timezone.utc)
    matches = [
        {"matched_at": now - timedelta(days=2),
         "tender_estimated_value_eur": 1_000_000, "user_status": "new"},
        {"matched_at": now - timedelta(days=40),  # εκτός window
         "tender_estimated_value_eur": 9_000_000, "user_status": "new"},
        {"matched_at": now - timedelta(days=10),
         "tender_estimated_value_eur": 500_000, "user_status": "won"},
    ]
    v = value_summary(matches, drafts_count=4, funding_upcoming=3,
                      signals_total=6366, days=30, now=now)
    assert v["new_matches"] == 2
    assert v["opportunities_eur"] == 1_500_000.0
    assert v["won"] == 1
    assert v["won_eur"] == 500_000.0
    assert v["drafts"] == 4
    assert v["funding_upcoming"] == 3
    assert v["signals_total"] == 6366
    assert v["window_days"] == 30


def test_value_summary_handles_bad_values() -> None:
    now = datetime(2026, 10, 5, tzinfo=timezone.utc)
    matches = [
        {"matched_at": now, "tender_estimated_value_eur": "bad"},
        {"matched_at": "not-a-datetime", "tender_estimated_value_eur": 100},
        {"matched_at": now, "tender_estimated_value_eur": None},
    ]
    v = value_summary(matches, now=now)
    assert v["new_matches"] == 2
    assert v["opportunities_eur"] == 0.0


def test_value_summary_naive_datetime_treated_as_utc() -> None:
    now = datetime(2026, 10, 5, tzinfo=timezone.utc)
    matches = [{"matched_at": datetime(2026, 10, 4),
                "tender_estimated_value_eur": 10}]
    v = value_summary(matches, now=now)
    assert v["new_matches"] == 1
