"""Εφαρμογή/ενημέρωση Mongo indexes (idempotent) — χωρίς restart εφαρμογής.

Χρήση:
    python -m scripts.apply_indexes

Χρήσιμο πριν από restart όταν αλλάζουν indexes (π.χ. Φ0.3 text index
τίτλου+περιγραφής) ώστε το startup να μη μπλοκάρει σε μεγάλα rebuilds.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

from backend.db.indexes import ensure_indexes
from backend.db.mongo import close_client


async def _main() -> None:
    try:
        logger.info("applying indexes…")
        await ensure_indexes()
        logger.info("indexes applied")
    finally:
        await close_client()


if __name__ == "__main__":
    asyncio.run(_main())
