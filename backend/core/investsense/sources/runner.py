"""InvestSense runner — εκτελεί adapters → normalize → upsert signals, με
per-source απομόνωση σφαλμάτων και run log (`invest_ingest_runs`).
"""
from __future__ import annotations

from typing import Any

from loguru import logger

from backend.core.investsense.sources import ADAPTERS
from backend.core.investsense.sources.base import now_utc
from backend.core.investsense.sources.store import record_run, upsert_signals


async def ingest_source(
    db: Any, name: str, *, page_size: int = 100, max_pages: int = 1,
) -> dict[str, Any]:
    adapter = ADAPTERS.get(name)
    if adapter is None:
        return {"source": name, "status": "unknown_source", "stats": {}}
    started = now_utc()
    stats = {"inserted": 0, "updated": 0, "unchanged": 0}
    status, error = "ok", None
    try:
        raw_items = await adapter.fetch(page_size=page_size, max_pages=max_pages)
        normalized = []
        for raw in raw_items:
            try:
                item = adapter.normalize(raw)
            except Exception as exc:  # noqa: BLE001 — ένα κακό item δεν σκοτώνει run
                logger.debug("investsense {} normalize skip: {}", name, exc)
                continue
            if item:
                normalized.append(item)
        stats = await upsert_signals(db, name, normalized)
    except Exception as exc:  # noqa: BLE001
        status = "failed"
        error = f"{type(exc).__name__}: {str(exc)[:280]}".strip(": ")
        logger.warning("investsense ingest {} failed: {}", name, exc)
    await record_run(db, name, status=status, stats=stats, error=error,
                     started_at=started)
    return {"source": name, "status": status, "stats": stats, "error": error}


async def ingest_all(db: Any = None, *, max_pages: int = 1) -> dict[str, Any]:
    if db is None:
        from backend.db.mongo import get_db

        db = get_db()
    results = []
    for name in ADAPTERS:
        results.append(await ingest_source(db, name, max_pages=max_pages))
    return {
        "sources": results,
        "totals": {
            "inserted": sum(r["stats"].get("inserted", 0) for r in results),
            "updated": sum(r["stats"].get("updated", 0) for r in results),
            "unchanged": sum(r["stats"].get("unchanged", 0) for r in results),
            "failed": sum(1 for r in results if r["status"] != "ok"),
        },
    }
