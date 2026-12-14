"""Nav badges — per-user/org μετρητές με ΝΟΗΜΑ για το sidebar.

Αρχή: badge = «κάτι σε περιμένει», ΟΧΙ «υπάρχουν Ν εγγραφές».
Το portfolio badge μετράει ΜΟΝΟ alerts εταιρειών υπό παρακολούθηση
(monitored) του ΤΡΕΧΟΝΤΟΣ org — ώστε να συμβαδίζει με το sentinel feed.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/nav", tags=["nav"])


async def badge_counts(
    db: Any, user_id: Any, org_id: Any = None,
) -> dict[str, Any]:
    drafts = await db["drafts"].count_documents({"user_id": user_id})
    watchlist_unread = await db["watchlist_feed"].count_documents(
        {"user_id": user_id, "read": False})
    try:
        portfolio_alerts = 0
        if org_id is not None:
            # Only this org's watched companies; never the global monitored set.
            watched = [
                str(m.get("vat"))
                async for m in db["invest_sentinel_watch"].find(
                    {"org_id": org_id}, {"vat": 1})
                if m.get("vat")
            ]
            if watched:
                portfolio_alerts = await db["portfolio_alerts"].count_documents(
                    {"org_id": org_id, "seen": False,
                     "vat": {"$in": watched}})
    except Exception:  # noqa: BLE001
        portfolio_alerts = 0
    latest = await db["projects"].find_one({}, {"last_seen": 1},
                                           sort=[("last_seen", -1)])
    seen = (latest or {}).get("last_seen")
    return {
        "today_drafts": drafts,
        "watchlist_unread": watchlist_unread,
        "portfolio_alerts": portfolio_alerts,
        "data_updated_at": seen.isoformat() if hasattr(seen, "isoformat") else None,
    }


async def _org_id_for(request: Request, user: User) -> Any:
    try:
        from backend.core.tenancy import resolve_org_for_user

        org = await resolve_org_for_user(
            request.headers.get("host", ""), user.id)
        return org.get("_id") if org else None
    except Exception:  # noqa: BLE001
        return None


@router.get("/badges")
async def nav_badges(
    request: Request, user: User = Depends(get_current_user),
) -> dict[str, Any]:
    org_id = await _org_id_for(request, user)
    return await badge_counts(get_db(), user.id, org_id)
