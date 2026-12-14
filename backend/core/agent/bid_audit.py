from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.db.mongo import get_db

COLLECTION = "bid_approval_events"


async def record_bid_event(*, user_id: Any, bid_id: Any, action: str,
                           entity_type: str = "", entity_id: str = "",
                           previous: Any = None, current: Any = None,
                           metadata: dict[str, Any] | None = None) -> None:
    try:
        await get_db()[COLLECTION].insert_one({
            "user_id": user_id,
            "bid_id": bid_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": str(entity_id or ""),
            "previous": previous,
            "current": current,
            "metadata": metadata or {},
            "at": datetime.now(timezone.utc),
        })
    except Exception:  # noqa: BLE001
        pass
