"""Company economics — defaults & validation για margin/cost/capacity.

Οι default τιμές είναι **benchmarks με τομή ανά κατηγορία CPV**, ρητά
εκτιμήσεις (labeled) — ποτέ «αλήθεια». Ο χρήστης τις επιβεβαιώνει/αλλάζει
σε 60 δευτερόλεπτα στο Settings· χωρίς αυτά το EV δείχνει εύρος, όχι ψεύτικη
ακρίβεια.
"""
from __future__ import annotations

from typing import Any

# CPV 2ψήφιο → τυπικό μικτό περιθώριο (%)
SECTOR_MARGIN_DEFAULTS: dict[str, int] = {
    "30": 18, "32": 22, "33": 18, "34": 16, "44": 15, "45": 20, "48": 18,
    "50": 16, "55": 12, "60": 12, "63": 14, "64": 14, "71": 22, "72": 25,
    "73": 20, "79": 20, "80": 18, "85": 18, "90": 15, "92": 10, "98": 12,
}
DEFAULT_MARGIN_PCT = 18.0
DEFAULT_BID_COST_PCT = 1.5
RISK_APPETITES = ("low", "medium", "high")


def _clamp(value: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def _clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def normalize_sectors(sectors: Any) -> list[str]:
    out: list[str] = []
    for s in (sectors or []):
        digits = "".join(ch for ch in str(s) if ch.isdigit())[:2]
        if len(digits) == 2 and digits not in out:
            out.append(digits)
    return out[:12]


def defaults_for(priority_sectors: list[str] | None = None) -> dict[str, Any]:
    sectors = normalize_sectors(priority_sectors)
    if sectors:
        margins = [SECTOR_MARGIN_DEFAULTS.get(s, DEFAULT_MARGIN_PCT) for s in sectors]
        margin = round(sum(margins) / len(margins), 1)
    else:
        margin = DEFAULT_MARGIN_PCT
    return {
        "default_margin_pct": margin,
        "bid_cost_pct_of_value": DEFAULT_BID_COST_PCT,
        "team": {"bid_managers": 3, "presales": 4, "architects": 1, "legal": 1},
        "annual_bid_budget_eur": 120000,
        "priority_sectors": sectors,
        "risk_appetite": "medium",
        "source": "sector_defaults",
    }


def validate_economics(payload: dict[str, Any]) -> dict[str, Any]:
    team_in = payload.get("team") or {}
    return {
        "default_margin_pct": _clamp(payload.get("default_margin_pct"), 0, 60,
                                     DEFAULT_MARGIN_PCT),
        "bid_cost_pct_of_value": _clamp(payload.get("bid_cost_pct_of_value"), 0, 10,
                                        DEFAULT_BID_COST_PCT),
        "team": {
            "bid_managers": _clamp_int(team_in.get("bid_managers"), 0, 500, 3),
            "presales": _clamp_int(team_in.get("presales"), 0, 1000, 4),
            "architects": _clamp_int(team_in.get("architects"), 0, 500, 1),
            "legal": _clamp_int(team_in.get("legal"), 0, 200, 1),
        },
        "annual_bid_budget_eur": _clamp_int(payload.get("annual_bid_budget_eur"),
                                            0, 100_000_000, 120000),
        "priority_sectors": normalize_sectors(payload.get("priority_sectors")),
        "risk_appetite": (str(payload.get("risk_appetite") or "medium").lower()
                          if str(payload.get("risk_appetite") or "medium").lower()
                          in RISK_APPETITES else "medium"),
        "source": "user",
    }
