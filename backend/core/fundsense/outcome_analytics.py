"""FundSense — Outcome & ROI analytics (deterministic, small-n honest).

Διαβάζει τα `fs_outcomes` (state rows: saved/applied/won/lost), τα
συνδέει με τις προσκλήσεις (program) και παράγει funnel, win rate,
χρηματοδότηση, pipeline και κύκλο απόφασης.

Abstention: win rate μόνο με n≥3 αποφάσεις ανά πρόγραμμα — αλλιώς None.
Το «ROI» είναι χρηματοδότηση που κερδήθηκε + ενεργό pipeline· κόστος
προετοιμασίας δεν καταγράφεται, άρα δεν υπολογίζεται ψευδές ROI.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

ANALYTICS_VERSION = 1
MIN_DECIDED = 3


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def _pct(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def build_analytics(
    state_rows: list[dict[str, Any]],
    opportunity_by_sid: dict[str, dict[str, Any]],
    *,
    days: int = 365,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Pure: funnel + ανά-πρόγραμμα win rate + ποσά + κύκλος."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    rows = []
    for row in state_rows:
        state = str(row.get("state") or "")
        if state not in ("saved", "applied", "won", "lost"):
            continue
        updated = _as_dt(row.get("updated_at")) or _as_dt(
            row.get("created_at"))
        if updated is not None and updated < since:
            continue
        rows.append({**row, "state": state, "_updated": updated})

    states: dict[str, int] = {}
    for row in rows:
        states[row["state"]] = states.get(row["state"], 0) + 1
    applied = states.get("applied", 0) + states.get("won", 0) + \
        states.get("lost", 0)
    won = states.get("won", 0)
    lost = states.get("lost", 0)
    decided = won + lost

    by_program: dict[str, dict[str, Any]] = {}
    amounts: list[float] = []
    cycle: list[float] = []
    for row in rows:
        sid = str(row.get("source_id") or "")
        opp = opportunity_by_sid.get(sid) or {}
        program = str(opp.get("program") or opp.get("source")
                      or "Άγνωστο πρόγραμμα")[:80]
        bucket = by_program.setdefault(program, {
            "saved": 0, "applied": 0, "won": 0, "lost": 0,
            "awarded_eur": 0.0,
        })
        bucket[row["state"]] += 1
        if row["state"] == "won":
            amount = row.get("awarded_eur")
            if amount is None:
                amount = row.get("amount_eur")
            if isinstance(amount, (int, float)) and amount > 0:
                bucket["awarded_eur"] += float(amount)
                amounts.append(float(amount))
            created = _as_dt(row.get("created_at"))
            if created and row["_updated"]:
                delta = (row["_updated"] - created).days
                if 0 <= delta <= 3650:
                    cycle.append(float(delta))

    programs = []
    for name, b in by_program.items():
        prog_decided = b["won"] + b["lost"]
        programs.append({
            "program": name,
            "saved": b["saved"], "applied": b["applied"],
            "won": b["won"], "lost": b["lost"],
            "decided": prog_decided,
            "won_rate": (_pct(b["won"], prog_decided)
                         if prog_decided >= MIN_DECIDED else None),
            "awarded_eur": round(b["awarded_eur"], 2),
        })
    programs.sort(key=lambda p: (-p["decided"], -p["awarded_eur"]))

    pipeline_eur = 0.0
    pipeline_n = 0
    for row in rows:
        if row["state"] != "applied":
            continue
        opp = opportunity_by_sid.get(str(row.get("source_id") or "")) or {}
        budget = opp.get("budget_eur")
        if isinstance(budget, (int, float)) and budget > 0:
            pipeline_eur += float(budget)
            pipeline_n += 1

    return {
        "version": ANALYTICS_VERSION,
        "days": days,
        "since": since.isoformat(),
        "funnel": {
            "saved": states.get("saved", 0),
            "applied": applied, "won": won, "lost": lost,
            "decided": decided,
            "applied_rate": _pct(applied, states.get("saved", 0) + applied),
        },
        "won_rate": _pct(won, decided) if decided >= MIN_DECIDED else None,
        "won_eur": round(sum(amounts), 2) if amounts else 0.0,
        "won_n_with_amount": len(amounts),
        "median_won_eur": round(median(amounts), 2) if amounts else None,
        "pipeline_eur": round(pipeline_eur, 2),
        "pipeline_n": pipeline_n,
        "median_cycle_days": round(median(cycle), 1) if cycle else None,
        "programs": programs[:10],
        "notes": [
            "Win rate μόνο με ≥3 αποφάσεις (won/lost) — αλλιώς κενό.",
            "Το pipeline αθροίζει ενδεικτικούς προϋπολογισμούς προσκλήσεων "
            "που δηλώθηκαν «applied» — δεν είναι εγγυημένη χρηματοδότηση.",
            "Κόστος προετοιμασίας δεν καταγράφεται· δεν υπολογίζεται ROI.",
        ],
    }
