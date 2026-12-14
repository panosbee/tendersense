"""Tests για FundSense catalog (pure) — mapping, urgency, sorting, summary."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.fundsense.catalog import (
    funded_row,
    opportunity_row,
    sort_opportunities,
    summarize,
)

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)


def _opp(**kw) -> dict:
    base = {
        "_id": "1", "source": "eu_ft", "source_id": "HORIZON-X",
        "title": "Call X", "program": "Horizon Europe",
        "source_url": "https://x", "call_status": "open",
        "deadline": NOW + timedelta(days=30), "budget_eur": 1_000_000,
        "region": "ΕΕ",
    }
    base.update(kw)
    return base


def test_opportunity_row_urgency() -> None:
    expiring = opportunity_row(_opp(deadline=NOW + timedelta(days=5)), NOW)
    assert expiring["urgency"] == "expiring"
    assert expiring["days_left"] == 5
    assert expiring["deadline"] == "2026-10-07"

    open_row = opportunity_row(_opp(deadline=NOW + timedelta(days=40)), NOW)
    assert open_row["urgency"] == "open"

    forecast = opportunity_row(
        _opp(call_status="forecast", deadline=NOW + timedelta(days=200)), NOW)
    assert forecast["urgency"] == "forecast"

    no_dl = opportunity_row(_opp(deadline=None), NOW)
    assert no_dl["urgency"] == "open" and no_dl["days_left"] is None


def test_sort_opportunities_order() -> None:
    rows = [
        opportunity_row(_opp(source_id="F", call_status="forecast",
                             deadline=NOW + timedelta(days=100)), NOW),
        opportunity_row(_opp(source_id="O2", deadline=NOW + timedelta(days=50)), NOW),
        opportunity_row(_opp(source_id="E", deadline=NOW + timedelta(days=3)), NOW),
        opportunity_row(_opp(source_id="O1", deadline=NOW + timedelta(days=20)), NOW),
        opportunity_row(_opp(source_id="C", call_status="closed"), NOW),
    ]
    order = [r["source_id"] for r in sort_opportunities(rows)]
    assert order == ["E", "O1", "O2", "F", "C"]


def test_funded_row() -> None:
    row = funded_row({
        "_id": "x", "source_id": "101285692", "title": "Project A",
        "acronym": "QLAIM", "status": "SIGNED",
        "start_date": datetime(2027, 12, 1, tzinfo=timezone.utc),
        "end_date": datetime(2029, 11, 30, tzinfo=timezone.utc),
        "ec_contribution_eur": 200400.0, "total_cost_eur": None,
        "keywords": ["a", "b", "c", "d", "e", "f", "g"],
        "source_url": "https://cordis.europa.eu/project/id/101285692",
    })
    assert row["acronym"] == "QLAIM"
    assert row["start_date"] == "2027-12-01"
    assert row["ec_contribution_eur"] == 200400.0
    assert len(row["keywords"]) == 6


def test_summarize() -> None:
    rows = [
        opportunity_row(_opp(source_id="1", deadline=NOW + timedelta(days=3)), NOW),
        opportunity_row(_opp(source_id="2"), NOW),
        opportunity_row(_opp(source_id="3", call_status="forecast"), NOW),
    ]
    stats = summarize(rows)
    assert stats["total"] == 3
    assert stats["open"] == 2
    assert stats["forecast"] == 1
    assert stats["expiring"] == 1
    assert stats["with_budget"] == 3


def test_opportunity_row_closes_expired_open() -> None:
    from datetime import datetime, timedelta, timezone

    from backend.core.fundsense.catalog import opportunity_row

    now = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)
    expired = {"source_id": "X", "source": "eu_ft", "title": "T",
               "call_status": "open",
               "deadline": now - timedelta(days=10)}
    row = opportunity_row(expired, now)
    assert row["status"] == "closed"
    assert row["urgency"] == "closed"

    future = {**expired, "deadline": now + timedelta(days=10)}
    assert opportunity_row(future, now)["status"] == "open"
