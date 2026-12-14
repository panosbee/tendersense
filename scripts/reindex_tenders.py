"""Reindex tenders στο Qdrant — μετά από αλλαγές στο doc text (π.χ. Φ1.1
enriched_text στο semantic document του tender).

Χρήση:
    python -m scripts.reindex_tenders                  # active tenders
    python -m scripts.reindex_tenders --status ""      # όλα
    python -m scripts.reindex_tenders --only-enriched  # μόνο όσα έχουν enriched_text
    python -m scripts.reindex_tenders --limit 5000
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

from backend.core.embeddings.tender_indexer import index_tenders
from backend.db.mongo import close_client, get_db
from backend.models.tender import Tender


async def run(args: argparse.Namespace) -> int:
    db = get_db()
    query: dict = {}
    if args.status:
        query["status"] = args.status
    if getattr(args, "only_enriched", False):
        # Μόνο όσα έχουν enriched_text — τα υπόλοιπα έχουν ίδιο doc text,
        # οπότε το reindex δεν αλλάζει τίποτα (76% λιγότερη δουλειά).
        query["enriched_text"] = {"$ne": ""}

    # Pagination στο _id: κάθε σελίδα είναι ΝΕΑ query — άτρωτο σε
    # CursorNotFound (το local embedding αργεί >10' και ο server cursor
    # λήγει, όπως έγινε στο πρώτο run).
    batch: list[Tender] = []
    total = 0
    last_id = None
    scanned = 0
    while True:
        page_query = dict(query)
        if last_id is not None:
            page_query["_id"] = {"$gt": last_id}
        docs = await db.tenders.find(page_query).sort("_id", 1).limit(64).to_list(64)
        if not docs:
            break
        last_id = docs[-1]["_id"]
        for doc in docs:
            scanned += 1
            try:
                batch.append(Tender.model_validate(doc))
            except Exception as exc:  # noqa: BLE001
                logger.warning("reindex: skip {}: {}", doc.get("source_id"), exc)
        if len(batch) >= 64:
            total += index_tenders(batch)
            batch = []
            logger.info("reindex progress: scanned={} indexed={}", scanned, total)
    if batch:
        total += index_tenders(batch)
    logger.info("reindex done: scanned={} indexed={} tenders", scanned, total)
    return total


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--status", default="active")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--only-enriched", action="store_true")
    args = parser.parse_args()
    asyncio.run(_main(args))


async def _main(args: argparse.Namespace) -> None:
    try:
        await run(args)
    finally:
        await close_client()


if __name__ == "__main__":
    main()
