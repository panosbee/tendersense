"""InvestSense signals store — upsert με checksum + events στο κεντρικό ledger.

Change detection (πλάνο #56): ΙΔΙΟ checksum → μόνο last_seen, **ΚΑΝΕΝΑ event**,
καμία AI κλήση. Νέο signal → `investment_signal_created`. Αλλαγή → revision+1
+ `investment_signal_changed`. Fail-safe: αποτυχία ledger ΔΕΝ σπάει το ingest.
"""
from __future__ import annotations

from typing import Any

from loguru import logger

from backend.core.investsense.sources.base import content_checksum, now_utc

COLLECTION = "invest_signals"
RUNS = "invest_ingest_runs"


async def _emit_event(event_type: str, item: dict[str, Any]) -> None:
    """Investment event στο κεντρικό ledger — ΠΟΤΕ δεν ρίχνει τον caller."""
    try:
        from backend.core.agent.event_ledger import record_event

        entity = f"invest:{item.get('source')}:{item.get('source_id')}"
        refs = [str(r) for r in (
            item.get("project_key"), item.get("ada"), item.get("adam"))
            if r]
        await record_event(
            event_type=event_type,
            entity=entity,
            refs=refs,
            source=str(item.get("source") or "investsense"),
            payload={
                "title": item.get("title"),
                "signal_type": item.get("signal_type"),
                "stage": item.get("stage"),
                "budget_eur": item.get("budget_eur"),
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("investsense event emit failed: {}", exc)


async def _try_link(db: Any, doc_id: Any, item: dict[str, Any]) -> None:
    """Canonical project linking — fail-safe (ποτέ δεν ρίχνει το ingest)."""
    try:
        from backend.core.investsense.linking import link_signal

        link = await link_signal(db, item)
        if link:
            await db[COLLECTION].update_one({"_id": doc_id}, {"$set": link})
    except Exception as exc:  # noqa: BLE001
        logger.warning("investsense link failed: {}", exc)


async def upsert_signals(
    db: Any, source: str, items: list[dict[str, Any]],
) -> dict[str, int]:
    """Ίδιο contract με fundsense store.upsert_documents + events."""
    stats = {"inserted": 0, "updated": 0, "unchanged": 0}
    for item in items:
        item = dict(item)
        item["source"] = source
        item["checksum"] = content_checksum(item)
        existing = await db[COLLECTION].find_one(
            {"source": source, "source_id": item["source_id"]},
            {"_id": 1, "checksum": 1})
        now = now_utc()
        if not existing:
            res = await db[COLLECTION].insert_one({
                **item, "first_seen": now, "last_seen": now,
                "updated_at": now, "revision": 1,
            })
            stats["inserted"] += 1
            await _emit_event("investment_signal_created", item)
            await _try_link(db, res.inserted_id, item)
        elif existing.get("checksum") != item["checksum"]:
            await db[COLLECTION].update_one(
                {"_id": existing["_id"]},
                {"$set": {**item, "last_seen": now, "updated_at": now},
                 "$inc": {"revision": 1}})
            stats["updated"] += 1
            await _emit_event("investment_signal_changed", item)
        else:
            await db[COLLECTION].update_one(
                {"_id": existing["_id"]}, {"$set": {"last_seen": now}})
            stats["unchanged"] += 1
    return stats


async def record_run(
    db: Any, source: str, *,
    status: str,
    stats: dict[str, int],
    error: str | None,
    started_at: Any,
) -> None:
    from datetime import datetime, timezone

    finished = datetime.now(timezone.utc)
    await db[RUNS].insert_one({
        "source": source,
        "status": status,
        "stats": stats,
        "error": error,
        "started_at": started_at,
        "finished_at": finished,
        "duration_ms": int((finished - started_at).total_seconds() * 1000),
    })
