"""Backfill ``cpv_root_*`` boolean flags onto existing tender vectors.

Run once after introducing the per-root metadata flags in
``backend/core/embeddings/tender_indexer._metadata``.

Usage:
    python -m scripts.backfill_tender_cpv_roots
"""
from __future__ import annotations

import asyncio

from loguru import logger

from backend.core.embeddings.tender_indexer import update_tender_metadata
from backend.core.matching.service import _doc_to_tender
from backend.db.mongo import get_db


BATCH = 200


async def main() -> None:
    db = get_db()
    cursor = db.tenders.find({}, no_cursor_timeout=True)
    batch: list = []
    total = 0
    updated = 0
    skipped = 0
    async for doc in cursor:
        try:
            t = _doc_to_tender(doc)
        except Exception as exc:  # noqa: BLE001
            logger.warning("skip malformed tender {}: {}", doc.get("_id"), exc)
            skipped += 1
            continue
        batch.append(t)
        total += 1
        if len(batch) >= BATCH:
            updated += update_tender_metadata(batch)
            batch.clear()
            logger.info("backfill progress: {} processed, {} updated", total, updated)
    if batch:
        updated += update_tender_metadata(batch)
    logger.info(
        "backfill done: total={} updated={} skipped={}",
        total, updated, skipped,
    )


if __name__ == "__main__":
    asyncio.run(main())
