"""Tests για Optimizer & Backtesting v1 (pure)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.company_bi.backtest import (
    backtest_report,
    stage_first_dates,
    strategy_stats,
    transition_stats,
)
from backend.core.company_bi.optimizer import (
    APPETITE_EXPOSURE,
    effort_for,
    optimize,
)

D0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _entry(title: str, value: float, expected: float, sector: str = "Πληροφορική",
           cpv: str = "72", deadline: str = "2026-10-15") -> dict:
    return {"title": title, "value_eur": value, "expected_eur": expected,
            "expected_gross_eur": round(expected * 0.2), "sector": sector,
            "cpv_prefix": cpv, "deadline": deadline, "buyer": "Δήμος"}


ECON = {
    "bid_cost_pct_of_value": 1.0,
    "annual_bid_budget_eur": 120000,
    "team": {"bid_managers": 3, "presales": 4, "architects": 1, "legal": 1},
    "risk_appetite": "medium",
}


def test_effort_bands() -> None:
    assert effort_for(100_000) == (40, 60)
    assert effort_for(500_000) == (80, 120)
    assert effort_for(5_000_000) == (160, 240)
    assert effort_for(None) == (40, 60)


def test_optimizer_budget_constraint() -> None:
    entries = [_entry(f"E{i}", 300_000, 60_000, sector=f"Κλάδος{i}", cpv=f"{70+i}")
               for i in range(10)]
    plan = optimize(entries, ECON, budget_eur=9000)  # 3 items × 3000 κόστος
    totals = plan["totals"]
    assert totals["bid_cost_eur"] == 9000
    assert totals["selected_count"] == 3
    assert any(r["reason"] == "budget" for r in plan["rejected"])


def test_optimizer_hours_constraint() -> None:
    entries = [_entry(f"E{i}", 2_000_000, 200_000, sector=f"Κλάδος{i}", cpv=f"{70+i}")
               for i in range(20)]
    econ = dict(ECON, team={"bid_managers": 1, "presales": 1})
    plan = optimize(entries, econ, horizon_days=90, budget_eur=10_000_000)
    reasons = {r["reason"] for r in plan["rejected"]}
    assert any("bid managers" in r or "presales" in r for r in reasons)
    assert plan["totals"]["bm_hours_used"] <= plan["totals"]["bm_hours_cap"]


def test_optimizer_rejects_no_value() -> None:
    entries = [{"title": "Χωρίς αξία", "value_eur": None, "expected_eur": 100,
                "sector": "Άλλο", "cpv_prefix": None, "deadline": None}]
    plan = optimize(entries, ECON)
    assert plan["totals"]["selected_count"] == 0
    assert plan["rejected"][0]["reason"] == "χωρίς γνωστή αξία/EV"


def test_optimizer_sector_cap_allows_first_but_limits_more() -> None:
    entries = [_entry(f"E{i}", 500_000, 100_000, sector="Υγεία", cpv="33")
               for i in range(5)]
    plan = optimize(entries, ECON, budget_eur=10_000_000)
    # medium appetite: το πρώτο περνά, τα επόμενα κόβονται λόγω έκθεσης
    assert plan["totals"]["selected_count"] == 1
    assert any("έκθεση κλάδου" in r["reason"] for r in plan["rejected"])
    assert APPETITE_EXPOSURE["medium"] == 0.5


def test_backtest_stage_first_dates() -> None:
    dates = stage_first_dates([
        {"stage": "funding_call", "date": D0 + timedelta(days=5)},
        {"stage": "funding_call", "date": D0},
        {"stage": "tendered", "date": D0 + timedelta(days=100)},
        {"stage": "tendered", "date": None},
    ])
    assert dates["funding_call"] == D0
    assert (dates["tendered"] - D0).days == 100


def test_backtest_strategy_conversion_and_lead_time() -> None:
    projects = [
        {"stage_history": [
            {"stage": "funding_call", "date": D0},
            {"stage": "tendered", "date": D0 + timedelta(days=100)},
        ]},
        {"stage_history": [
            {"stage": "funding_call", "date": D0},
            {"stage": "tendered", "date": D0 + timedelta(days=200)},
        ]},
        {"stage_history": [  # tender ΠΡΙΝ το σήμα → δεν μετράει
            {"stage": "tendered", "date": D0},
            {"stage": "funding_call", "date": D0 + timedelta(days=30)},
        ]},
    ]
    funding = next(s for s in strategy_stats(projects) if s["key"] == "funding")
    assert funding["n"] == 2
    assert funding["conversion_pct"] == 1.0
    assert funding["median_days"] == 150.0


def test_backtest_multi_signal_requires_two_stages() -> None:
    projects = [
        {"stage_history": [
            {"stage": "funding_call", "date": D0},
            {"stage": "included", "date": D0 + timedelta(days=10)},
            {"stage": "tendered", "date": D0 + timedelta(days=80)},
        ]},
        {"stage_history": [
            {"stage": "funding_call", "date": D0},
            {"stage": "tendered", "date": D0 + timedelta(days=50)},
        ]},
    ]
    multi = next(s for s in strategy_stats(projects) if s["key"] == "multi")
    assert multi["n"] == 1
    assert multi["median_days"] == 80.0


def test_transition_stats() -> None:
    projects = [{"stage_history": [
        {"stage": "a", "date": D0},
        {"stage": "b", "date": D0 + timedelta(days=10)},
        {"stage": "c", "date": D0 + timedelta(days=40)},
    ]}]
    rows = transition_stats(projects)
    ab = next(r for r in rows if r["from"] == "a" and r["to"] == "b")
    bc = next(r for r in rows if r["from"] == "b" and r["to"] == "c")
    assert ab["median_days"] == 10.0
    assert bc["median_days"] == 30.0


def test_backtest_report_shape() -> None:
    report = backtest_report([])
    assert report["projects_total"] == 0
    assert report["projects_tendered"] == 0
    assert "methodology" in report
