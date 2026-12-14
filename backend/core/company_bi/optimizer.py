"""Portfolio Optimizer v1 — explainable κατανομή περιορισμένων πόρων.

Αρχές:
- Deterministic greedy knapsack με ΟΡΑΤΟΥΣ περιορισμούς (budget, ώρες ομάδας,
  έκθεση ανά κλάδο) — κάθε απόρριψη έχει αιτία, κάθε επιλογή είναι εξηγήσιμη.
- Οι υποθέσεις effort/cost είναι ρητά assumptions (και επιστρέφονται στο UI),
  όχι κρυφή μαγεία. Ο χρήστης μπορεί να τις αλλάξει μέσω economics.
- Risk appetite → μέγιστη έκθεση ανά κλάδο (low 0.35 / medium 0.5 / high 0.65).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

HOURS_PER_DAY = 6.0
EFFORT_BANDS: tuple[tuple[float, float, float], ...] = (
    # (μέγιστη αξία €, bid manager ώρες, presales ώρες)
    (250_000, 40, 60),
    (1_000_000, 80, 120),
    (float("inf"), 160, 240),
)
APPETITE_EXPOSURE = {"low": 0.35, "medium": 0.5, "high": 0.65}


def effort_for(value_eur: float | None) -> tuple[float, float]:
    v = float(value_eur or 0)
    for limit, bm, pr in EFFORT_BANDS:
        if v <= limit:
            return bm, pr
    return EFFORT_BANDS[-1][1], EFFORT_BANDS[-1][2]


def optimize(
    entries: list[dict[str, Any]],
    economics: dict[str, Any] | None,
    *,
    budget_eur: float | None = None,
    horizon_days: int = 90,
    max_sector_share: float | None = None,
) -> dict[str, Any]:
    econ = economics or {}
    team = econ.get("team") or {}
    bid_cost_pct = float(econ.get("bid_cost_pct_of_value") or 1.5)
    annual_budget = float(econ.get("annual_bid_budget_eur") or 120000)
    appetite = str(econ.get("risk_appetite") or "medium")
    priority = set(econ.get("priority_sectors") or [])

    if budget_eur is None:
        budget_eur = round(annual_budget * horizon_days / 365)
    if max_sector_share is None:
        max_sector_share = APPETITE_EXPOSURE.get(appetite, 0.5)

    bm_cap = max(1.0, float(team.get("bid_managers") or 3)) * HOURS_PER_DAY * horizon_days
    pr_cap = max(1.0, float(team.get("presales") or 4)) * HOURS_PER_DAY * horizon_days

    now = datetime.now(timezone.utc)
    candidates: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for e in entries:
        value = e.get("value_eur")
        expected = float(e.get("expected_eur") or 0)
        if not value or expected <= 0:
            rejected.append({"title": e.get("title"), "reason": "χωρίς γνωστή αξία/EV"})
            continue
        bm_h, pr_h = effort_for(value)
        cost = round(float(value) * bid_cost_pct / 100)
        weight = bm_h / bm_cap + pr_h / pr_cap
        candidates.append({
            **e, "bm_h": bm_h, "pr_h": pr_h, "cost_eur": cost,
            "density": expected / max(weight, 1e-9),
        })

    candidates.sort(key=lambda c: (-c["density"], c.get("deadline") or "9999"))

    selected: list[dict[str, Any]] = []
    used_cost = used_bm = used_pr = 0.0
    sector_value: dict[str, float] = {}
    selected_expected = 0.0
    for c in candidates:
        sector = c.get("sector") or "Άλλο"
        is_priority = any(
            p and str(c.get("cpv_prefix") or "").startswith(p)
            for p in priority
        )
        share_cap = max_sector_share * (1.5 if is_priority else 1.0)
        if used_cost + c["cost_eur"] > budget_eur:
            rejected.append({"title": c.get("title"), "reason": "budget"})
            continue
        if used_bm + c["bm_h"] > bm_cap:
            rejected.append({"title": c.get("title"), "reason": "bid managers (ώρες)"})
            continue
        if used_pr + c["pr_h"] > pr_cap:
            rejected.append({"title": c.get("title"), "reason": "presales (ώρες)"})
            continue
        new_expected = selected_expected + float(c["expected_eur"])
        new_sector = sector_value.get(sector, 0.0) + float(c["expected_eur"])
        first_in_sector = sector_value.get(sector, 0.0) == 0.0
        if (not first_in_sector and new_expected > 0
                and new_sector / new_expected > share_cap):
            rejected.append({"title": c.get("title"), "reason": f"έκθεση κλάδου {sector}"})
            continue
        selected.append(c)
        used_cost += c["cost_eur"]
        used_bm += c["bm_h"]
        used_pr += c["pr_h"]
        selected_expected = new_expected
        sector_value[sector] = new_sector

    out_selected = [{
        "title": c.get("title"), "buyer": c.get("buyer"),
        "deadline": c.get("deadline"), "status": c.get("status"),
        "value_eur": c.get("value_eur"), "expected_eur": c.get("expected_eur"),
        "expected_gross_eur": c.get("expected_gross_eur"),
        "cost_eur": c.get("cost_eur"), "sector": c.get("sector"),
        "effort": {"bid_managers_h": c["bm_h"], "presales_h": c["pr_h"]},
    } for c in selected]

    return {
        "selected": out_selected,
        "rejected": rejected[:20],
        "totals": {
            "selected_count": len(selected),
            "expected_eur": round(selected_expected),
            "gross_eur": round(sum(float(c.get("expected_gross_eur") or 0) for c in selected)),
            "bid_cost_eur": round(used_cost),
            "bm_hours_used": round(used_bm), "bm_hours_cap": round(bm_cap),
            "presales_hours_used": round(used_pr), "presales_hours_cap": round(pr_cap),
            "budget_used_eur": round(used_cost), "budget_cap_eur": round(budget_eur),
        },
        "assumptions": [
            f"Ορίζοντας: {horizon_days} ημέρες · προϋπολογισμός: €{round(budget_eur):,}",
            f"Effort ανά ευκαιρία: κατά αξία ({EFFORT_BANDS[0][1]}-{EFFORT_BANDS[-1][1]}h BM)",
            f"Κόστος bid: {bid_cost_pct}% της αξίας",
            f"Μέγιστη έκθεση ανά κλάδο: {round(max_sector_share * 100)}% "
            f"(risk appetite: {appetite})",
        ],
        "generated_at": now.isoformat(),
    }
