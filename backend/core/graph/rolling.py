"""Rolling period completeness and production promotion rules."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

GRACE_DAYS = 7
REQUIRED_CONSECUTIVE_PASSES = 2


def period_bounds(period: str) -> tuple[datetime, datetime]:
    year, half = period[:4], period[4:].upper()
    if half not in ("H1", "H2"):
        raise ValueError("period must be YYYYH1 or YYYYH2")
    start = datetime(int(year), 1 if half == "H1" else 7, 1,
                     tzinfo=timezone.utc)
    end = (datetime(int(year), 7, 1, tzinfo=timezone.utc) if half == "H1"
           else datetime(int(year) + 1, 1, 1, tzinfo=timezone.utc))
    return start, end


def is_complete(period: str, max_date: datetime | None,
                *, grace_days: int = GRACE_DAYS) -> bool:
    if max_date is None:
        return False
    _, end = period_bounds(period)
    if max_date.tzinfo is None:
        max_date = max_date.replace(tzinfo=timezone.utc)
    return max_date >= end - timedelta(days=grace_days)


def production_gate(
    history: list[dict[str, Any]],
    *,
    current_period: str,
    current_complete: bool,
    current_passed: bool,
) -> dict[str, Any]:
    """Never promote on a partial or isolated validation."""
    passes = [h for h in history if h.get("passed")]
    consecutive = len(passes) >= REQUIRED_CONSECUTIVE_PASSES
    passed = bool(current_complete and current_passed and consecutive)
    if not current_complete:
        reason = "current period is incomplete"
    elif not current_passed:
        reason = "current validation gate failed"
    elif not consecutive:
        reason = "need consecutive validated periods"
    else:
        reason = "eligible for manual promotion"
    return {
        "passed": passed,
        "reason": reason,
        "current_period": current_period,
        "current_complete": current_complete,
        "current_passed": current_passed,
        "consecutive_passes": len(passes),
        "required": REQUIRED_CONSECUTIVE_PASSES,
    }
