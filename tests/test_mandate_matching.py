"""Tests: mandate ↔ signals matching (deterministic fingerprint)."""
from __future__ import annotations

from backend.core.investsense.matching import (
    match_mandate,
    score_mandate_signal,
)

_MANDATE = {
    "sectors": ["νοσοκομεία", "υγεία"],
    "ticket_min_eur": 5_000_000,
    "ticket_max_eur": 50_000_000,
    "geographies": ["Θεσσαλονίκη", "Μακεδονία"],
}
_SIGNAL = {
    "title": "Νέο Αντικαρκινικό Νοσοκομείο Θεσσαλονίκης μέσω ΣΔΙΤ",
    "authority": "Υπουργείο Υγείας",
    "budget_eur": 20_000_000,
    "stage": "market_testing",
    "source": "ppp_unit",
}


def test_full_match_scores_high():
    score, reasons = score_mandate_signal(_MANDATE, _SIGNAL)
    assert score >= 0.7
    joined = " ".join(reasons)
    assert "Τομέας" in joined
    assert "Budget" in joined
    assert "Γεωγραφία" in joined


def test_sector_only():
    score, reasons = score_mandate_signal(
        {"sectors": ["νοσοκομεία"]},
        {"title": "Νέο Νοσοκομείο Θεσσαλονίκης"})
    assert score > 0
    assert any("Τομέας" in r for r in reasons)
    assert score < 0.4  # μόνο ένα hit — μερικό


def test_ticket_outside_range():
    score, reasons = score_mandate_signal(
        {"ticket_min_eur": 1_000_000, "ticket_max_eur": 2_000_000},
        {"title": "X", "budget_eur": 99_000_000})
    assert score == 0.0
    assert reasons == []


def test_ticket_within_range():
    score, _ = score_mandate_signal(
        {"ticket_min_eur": 1_000_000, "ticket_max_eur": 50_000_000},
        {"title": "X", "budget_eur": 10_000_000})
    assert score == 0.3


def test_geography_match():
    score, reasons = score_mandate_signal(
        {"geographies": ["Θεσσαλονίκη"]},
        {"title": "Ανάπτυξη δικτύου Θεσσαλονίκης"})
    assert score == 0.15
    assert any("Γεωγραφία" in r for r in reasons)


def test_no_criteria_no_score():
    score, reasons = score_mandate_signal({}, _SIGNAL)
    assert score == 0.0
    assert reasons == []


def test_match_mandate_filters_and_sorts():
    weak = {"title": "Άσχετο έργο", "budget_eur": 1_000}
    strong = dict(_SIGNAL)
    out = match_mandate(_MANDATE, [weak, strong], min_score=0.25)
    assert len(out) == 1
    assert out[0]["title"] == strong["title"]
    assert out[0]["score"] >= 0.7
    assert out[0]["contractors"] == []


def test_match_mandate_limit():
    signals = [dict(_SIGNAL, title=f"Νοσοκομείο Θεσσαλονίκης {i}")
               for i in range(30)]
    out = match_mandate(_MANDATE, signals, limit=5)
    assert len(out) == 5
