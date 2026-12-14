"""Backfill/incremental indexing των pre-tender docs στο Qdrant.

Χρήση:
    python -m scripts.index_pre_tender_rag              # όλα όσα λείπουν
    python -m scripts.index_pre_tender_rag --limit 500  # μεγαλύτερα batches
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.db.mongo import close_client  # noqa: E402
from backend.core.documents.pre_tender_index import index_pending_pre_tender  # noqa: E402
from loguru import logger  # noqa: E402


async def run(limit: int) -> None:
    round_no = 0
    while True:
        round_no += 1
        stats = await index_pending_pre_tender(limit_per_corpus=limit)
        logger.info("pre-tender index round {}: {}", round_no, stats)
        if not stats.get("total_indexed"):
            break
    await close_client()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=300)
    args = parser.parse_args()
    asyncio.run(run(args.limit))


if __name__ == "__main__":
    main()
