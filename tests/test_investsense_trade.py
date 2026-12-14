"""Tests: Trade Credit — parse/resolution analytics (pure)."""
from __future__ import annotations

from backend.core.investsense.trade import (detect_columns, parse_number,
                                            portfolio_analytics,
                                            portfolio_to_markdown)


def test_detect_columns_greek_and_english() -> None:
    cols = detect_columns(["Πελάτης", "ΑΦΜ", "Υπόλοιπο", "Ληξιπρόθεσμα",
                           "Όροι (ημέρες)", "Χώρα"])
    assert cols["name"] == 0 and cols["afm"] == 1
    assert cols["balance"] == 2 and cols["overdue"] == 3
    assert cols["terms"] == 4 and cols["country"] == 5
    cols2 = detect_columns(["Customer", "VAT", "Amount"])
    assert cols2["name"] == 0 and cols2["afm"] == 1 and cols2["balance"] == 2


def test_parse_number_formats() -> None:
    assert parse_number("1.234,56") == 1234.56
    assert parse_number("€ 1,234.56") == 1234.56
    assert parse_number("2000") == 2000.0
    assert parse_number("") is None
    assert parse_number(None) is None


def test_parse_csv_receivables() -> None:
    from backend.core.investsense.trade import parse_aged_receivables

    csv_bytes = ("Πελάτης;ΑΦΜ;Υπόλοιπο;Ληξιπρόθεσμα\n"
                 "ΑΛΦΑ ΑΕ;123456789;10.000,50;2.000,00\n"
                 "ΒΗΤΑ ΟΕ;;5.000;0\n"
                 ";999;1.000\n").encode("utf-8")
    rows = parse_aged_receivables(csv_bytes, "x.csv")
    assert len(rows) == 2  # κενή επωνυμία skipped
    assert rows[0]["name"] == "ΑΛΦΑ ΑΕ"
    assert rows[0]["balance_eur"] == 10000.50
    assert rows[0]["overdue_eur"] == 2000.0
    assert rows[1]["afm"] is None


def test_parse_csv_missing_columns_raises() -> None:
    import pytest

    from backend.core.investsense.trade import parse_aged_receivables

    with pytest.raises(ValueError):
        parse_aged_receivables(b"foo;bar\n1;2\n", "x.csv")


def test_portfolio_analytics_concentration_and_flags() -> None:
    buyers = [
        {"name": "A", "balance_eur": 600_000, "overdue_eur": 0,
         "sanctions": {"hit": True, "name": "A"},
         "risk_direction": {"level": "deteriorating", "label": "Επιδεινούμενη"}},
        {"name": "B", "balance_eur": 200_000, "overdue_eur": 350_000},
        {"name": "C", "balance_eur": 200_000, "overdue_eur": 0},
    ]
    a = portfolio_analytics(buyers)
    assert a["total_balance_eur"] == 1_000_000
    assert a["top1_pct"] == 60.0
    assert a["top3_pct"] == 100.0
    codes = {f["code"] for f in a["flags"]}
    assert "sanctions" in codes
    assert "concentration_top1" in codes
    assert "overdue" in codes
    assert "risk_direction" in codes


def test_portfolio_to_markdown() -> None:
    md = portfolio_to_markdown({
        "label": "X", "analytics": portfolio_analytics(
            [{"name": "A", "balance_eur": 100, "overdue_eur": 0}]),
        "buyers": [{"name": "A", "balance_eur": 100}]})
    assert "## Σύνοψη" in md and "Top αγοραστές" in md
    assert "δεν αποτελεί πιστωτική απόφαση" in md.lower()
