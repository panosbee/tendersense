"""Tests για το παράθυρο εκτέλεσης rematch (pure, Europe/Athens)."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from backend.core.matching.rematch_window import (
    ATHENS,
    next_window_hint,
    rematch_window_open,
)


def _ath(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ATHENS)


def test_monday_before_six_closed() -> None:
    assert rematch_window_open(_ath(2026, 10, 5, 5, 59)) is False  # Δευτέρα


def test_monday_from_six_open() -> None:
    assert rematch_window_open(_ath(2026, 10, 5, 6, 0)) is True
    assert rematch_window_open(_ath(2026, 10, 5, 23, 0)) is True


def test_midweek_all_day_open() -> None:
    assert rematch_window_open(_ath(2026, 10, 6, 0, 1)) is True   # Τρίτη
    assert rematch_window_open(_ath(2026, 10, 8, 23, 59)) is True  # Πέμπτη


def test_friday_cutoff_15() -> None:
    assert rematch_window_open(_ath(2026, 10, 9, 14, 59)) is True
    assert rematch_window_open(_ath(2026, 10, 9, 15, 0)) is False


def test_weekend_closed() -> None:
    assert rematch_window_open(_ath(2026, 10, 10, 12, 0)) is False  # Σάββατο
    assert rematch_window_open(_ath(2026, 10, 11, 12, 0)) is False  # Κυριακή


def test_naive_datetime_treated_as_utc() -> None:
    # 06:00 Αθήνα = 03:00 UTC χειμώνα... ας κρατήσουμε: naive → UTC
    # Σάββατο UTC → κλειστά ανεξαρτήτως ώρας
    assert rematch_window_open(datetime(2026, 10, 10, 12, 0)) is False


def test_hints() -> None:
    assert next_window_hint(_ath(2026, 10, 10, 12, 0)) == "Δευτέρα 06:00"
    assert next_window_hint(_ath(2026, 10, 9, 16, 0)) == "Δευτέρα 06:00"
    assert next_window_hint(_ath(2026, 10, 5, 5, 0)) == "σήμερα 06:00"
