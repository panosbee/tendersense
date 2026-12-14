"""Backtesting v1 — ιστορική μέτρηση πάνω σε κλειστές αλυσίδες σταδίων.

Τι μετράμε (ειλικρινά, με n παντού):
- Ανά ΣΤΡΑΤΗΓΙΚΗ (π.χ. «Funding Confirmed»): από τα έργα που εμφάνισαν το
  σήμα, πόσα έφτασαν σε προκήρυξη ΜΕΤΑ το σήμα (% conversion) και σε πόσες
  ημέρες (median/P25/P75).
- Ανά ΜΕΤΑΒΑΣΗ (π.χ. funding_call→tendered): median χρόνος μετάβασης.

Δεν είναι prediction — είναι μέτρηση του τι έγινε, από τα πραγματικά
stage histories. Χωρίς επαρκές n → το λέμε, δεν το στρογγυλοποιούμε.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from backend.core.company_bi.awards import percentile

PRETENDER_STAGES = (
    "funding_call", "included", "commitment", "budget_revision",
    "programmatic", "feasibility", "technical_sheet",
)
STRATEGIES: tuple[dict[str, Any], ...] = (
    {"key": "funding", "label": "Funding Confirmed", "signals": ("funding_call",)},
    {"key": "budget", "label": "Budget Committed",
     "signals": ("included", "commitment", "budget_revision")},
    {"key": "technical", "label": "Technical Preparation",
     "signals": ("technical_sheet", "feasibility")},
    {"key": "multi", "label": "Multi-Signal (2+ στάδια)",
     "signals": PRETENDER_STAGES, "min_signals": 2},
)


def stage_first_dates(history: list[dict[str, Any]] | None) -> dict[str, datetime]:
    out: dict[str, datetime] = {}
    for h in history or []:
        stage, date = h.get("stage"), h.get("date")
        if not stage or not isinstance(date, datetime):
            continue
        if stage not in out or date < out[stage]:
            out[stage] = date
    return out


def _deltas(converted: list[tuple[datetime, datetime]]) -> dict[str, Any]:
    days = sorted((t - s).total_seconds() / 86400 for s, t in converted)
    return {
        "n_converted": len(days),
        "median_days": round(percentile(days, 0.5), 1) if days else None,
        "p25_days": round(percentile(days, 0.25), 1) if days else None,
        "p75_days": round(percentile(days, 0.75), 1) if days else None,
    }


def strategy_stats(projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for strat in STRATEGIES:
        n = 0
        converted_pairs: list[tuple[datetime, datetime]] = []
        for p in projects:
            dates = stage_first_dates(p.get("stage_history"))
            signals = [s for s in strat["signals"] if s in dates]
            if not signals or len(signals) < strat.get("min_signals", 1):
                continue
            first_signal = min(dates[s] for s in signals)
            tendered = dates.get("tendered")
            if tendered is None or tendered < first_signal:
                continue
            n += 1
            converted_pairs.append((first_signal, tendered))
        stats = {
            "key": strat["key"], "label": strat["label"], "n": n,
            "conversion_pct": round(len(converted_pairs) / n, 3) if n else None,
            **_deltas(converted_pairs),
        }
        out.append(stats)
    return out


def transition_stats(projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, str], list[float]] = {}
    for p in projects:
        dates = stage_first_dates(p.get("stage_history"))
        ordered = sorted(dates.items(), key=lambda kv: kv[1])
        for (a, da), (b, db) in zip(ordered, ordered[1:]):
            if a == b or db < da:
                continue
            buckets.setdefault((a, b), []).append((db - da).total_seconds() / 86400)
    rows = []
    for (a, b), deltas in buckets.items():
        deltas.sort()
        rows.append({
            "from": a, "to": b, "n": len(deltas),
            "median_days": round(percentile(deltas, 0.5), 1),
            "p25_days": round(percentile(deltas, 0.25), 1),
            "p75_days": round(percentile(deltas, 0.75), 1),
        })
    rows.sort(key=lambda r: -r["n"])
    return rows


def backtest_report(projects: list[dict[str, Any]]) -> dict[str, Any]:
    tendered = sum(
        1 for p in projects if "tendered" in stage_first_dates(p.get("stage_history"))
    )
    return {
        "projects_total": len(projects),
        "projects_tendered": tendered,
        "strategies": strategy_stats(projects),
        "transitions": transition_stats(projects)[:10],
        "methodology": (
            "Ιστορική μέτρηση από πραγματικά stage histories (project graph). "
            "Conversion = έφτασε σε tendered ΜΕΤΑ το σήμα. Δεν είναι πρόβλεψη· "
            "με μικρό n τα νούμερα είναι ενδεικτικά."
        ),
    }
