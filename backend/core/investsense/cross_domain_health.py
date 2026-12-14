"""Health and freshness checks for the cross-domain research layer."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

EVENT_STALE_HOURS = 4
GKG_STALE_HOURS = 6
CARD_STALE_HOURS = 48


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _age_hours(value: Any, now: datetime) -> float | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return round(max(0.0, (now - value).total_seconds() / 3600), 1)


async def health(db: Any) -> dict[str, Any]:
    now = _now()
    event_last = await db["gdelt_events"].find_one(
        {}, {"created_at": 1, "fetched_at": 1}, sort=[("created_at", -1)])
    gkg_last = await db["gdelt_gkg"].find_one(
        {}, {"created_at": 1, "fetched_at": 1}, sort=[("created_at", -1)])
    card_last = await db["cross_domain_cards"].find_one(
        {}, {"last_seen_at": 1}, sort=[("last_seen_at", -1)])
    event_age = _age_hours(
        (event_last or {}).get("created_at")
        or (event_last or {}).get("fetched_at"), now)
    gkg_age = _age_hours(
        (gkg_last or {}).get("created_at")
        or (gkg_last or {}).get("fetched_at"), now)
    card_age = _age_hours((card_last or {}).get("last_seen_at"), now)
    events_24h = await db["gdelt_events"].count_documents(
        {"created_at": {"$gte": now - timedelta(hours=24)}})
    gkg_24h = await db["gdelt_gkg"].count_documents(
        {"created_at": {"$gte": now - timedelta(hours=24)}})
    cards_24h = await db["cross_domain_cards"].count_documents(
        {"last_seen_at": {"$gte": now - timedelta(hours=24)}})

    alerts: list[str] = []
    if event_age is None:
        alerts.append("gdelt_events_never_ingested")
    elif event_age > EVENT_STALE_HOURS:
        alerts.append("gdelt_events_stale")
    if gkg_age is None:
        alerts.append("gdelt_gkg_never_ingested")
    elif gkg_age > GKG_STALE_HOURS:
        alerts.append("gdelt_gkg_stale")
    if card_age is not None and card_age > CARD_STALE_HOURS:
        alerts.append("cross_domain_cards_stale")

    status = "ok" if not alerts else "degraded"
    return {
        "generated_at": now.isoformat(),
        "status": status,
        "alerts": alerts,
        "feeds": {
            "gdelt_events": {
                "last_age_hours": event_age,
                "last_24h": events_24h,
                "slo_hours": EVENT_STALE_HOURS,
            },
            "gdelt_gkg": {
                "last_age_hours": gkg_age,
                "last_24h": gkg_24h,
                "slo_hours": GKG_STALE_HOURS,
            },
            "cross_domain_cards": {
                "last_age_hours": card_age,
                "last_24h": cards_24h,
                "slo_hours": CARD_STALE_HOURS,
            },
        },
        "note": ("No spike is not an outage. Status compares ingestion "
                 "freshness, not whether today produced a card."),
    }
