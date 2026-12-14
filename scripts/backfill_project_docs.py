"""Backfill: pre-tender έγγραφα που έχουν ήδη enriched_text → project_documents
+ RAG chunks (χωρίς νέο fetch — μόνο indexing ό,τι υπάρχει).

Χρήση:
    python -m scripts.backfill_project_docs --limit 0        # όλα
    python -m scripts.backfill_project_docs --limit 200      # δοκιμή
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

from backend.db.mongo import close_client, get_db


async def run(limit: int) -> None:
    from backend.core.documents.project_docs import store_project_document

    db = get_db()
    total_docs = 0
    total_chunks = 0
    specs = (
        ("funding_calls", "funding_calls", "enriched_text"),
        ("pre_tender_signals", "pre_tender_signals", "enriched_text"),
        ("deliberations", "deliberations", "description"),
    )
    for coll_name, src, text_field in specs:
        query = {text_field: {"$nin": ["", None]}}
        cursor = db[coll_name].find(
            query, {"_id": 1, "subject": 1, "title": 1, text_field: 1, "url": 1}
        )
        if limit:
            cursor = cursor.limit(limit)
        async for doc in cursor:
            text = (doc.get(text_field) or "").strip()
            if len(text) < 200:
                continue
            existing = await db["project_documents"].find_one(
                {"doc_kind": src, "source_id": str(doc["_id"]), "char_count": len(text)},
                {"_id": 1},
            )
            if existing:
                continue
            ada = (doc.get("url") or "").rsplit("/", 1)[-1] or None
            try:
                result = await store_project_document(
                    doc_kind=src,
                    source_id=str(doc["_id"]),
                    ada=ada,
                    title=(doc.get("subject") or doc.get("title") or "")[:200],
                    text=text,
                )
                total_docs += 1
                total_chunks += int(result.get("chunks") or 0)
                if total_docs % 100 == 0:
                    logger.info("backfill project docs: docs={} chunks={}", total_docs, total_chunks)
            except Exception as exc:  # noqa: BLE001
                logger.warning("backfill project-doc failed {}: {}", doc["_id"], exc)
    logger.info("backfill project docs done: docs={} chunks={}", total_docs, total_chunks)


async def _main(limit: int) -> None:
    try:
        await run(limit)
    finally:
        await close_client()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    asyncio.run(_main(args.limit))


if __name__ == "__main__":
    main()
