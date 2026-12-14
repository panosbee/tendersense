"""Usage metering — μηνιαίοι μετρητές ανά χρήστη για τα όρια των πλάνων.

Λιτό και ατομικό: `usage_counters` με {user_id, month:"YYYY-MM", kind, count}
και atomic $inc. Χρησιμοποιείται από:
- AI ενέργειες (consultant, μελλοντικά chat/drafts) → kind="ai_actions"
- External API calls (api_key_dependency) → kind="api_calls"
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.db.mongo import get_db

COLLECTION = "usage_counters"


def current_month(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"{now.year:04d}-{now.month:02d}"


async def bump(user_id: Any, kind: str, amount: int = 1) -> int:
    """Atomic increment και επιστροφή του νέου count."""
    db = get_db()
    doc = await db[COLLECTION].find_one_and_update(
        {"user_id": user_id, "month": current_month(), "kind": kind},
        {"$inc": {"count": amount}, "$set": {"updated_at": datetime.now(timezone.utc)}},
        upsert=True,
        return_document=True,
    )
    return int((doc or {}).get("count") or 0)


async def get_month(user_id: Any) -> dict[str, int]:
    db = get_db()
    out: dict[str, int] = {}
    async for row in db[COLLECTION].find(
            {"user_id": user_id, "month": current_month()}):
        out[str(row.get("kind"))] = int(row.get("count") or 0)
    return out


async def remaining(user: Any, kind: str, limit: int | None) -> int | None:
    if limit is None:
        return None
    used = (await get_month(user.id)).get(kind, 0)
    return max(0, limit - used)


async def ensure_within_limit(user: Any, kind: str, limit_key: str) -> None:
    """402 upgrade αν ξεπεράστηκε το μηνιαίο όριο (admins/enterprise: όχι όριο)."""
    from fastapi import HTTPException

    from backend.core.billing.plans import effective_plan, limit_for

    limit = limit_for(user, limit_key)
    if limit is None:
        return
    used = (await get_month(user.id)).get(kind, 0)
    if used >= limit:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "upgrade_required",
                "feature": kind,
                "plan": effective_plan(user),
                "message": (f"Έφτασες το μηνιαίο όριο AI ενεργειών του πλάνου σου "
                            f"({limit}). Αναβάθμισε από το /pricing."),
            },
        )
