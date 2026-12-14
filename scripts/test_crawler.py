"""Manual end-to-end test of the iSupplies crawler against a single subdomain.

Usage::

    python -m scripts.test_crawler --subdomain pagni
    python -m scripts.test_crawler --subdomain pagni --listing completed --max-pages 1
    python -m scripts.test_crawler --subdomain pagni --detail 455968
    python -m scripts.test_crawler --subdomain pagni --no-persist  # dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import json

from loguru import logger

from backend.core.crawler.http import close_all_clients
from backend.core.crawler.isupplies import (
    IsuppliesAuthority,
    fetch_detail,
    list_tenders,
)
from backend.core.embeddings.tender_indexer import index_tenders
from backend.db.mongo import close_client
from backend.db.repositories import tender_repo
from backend.logging_setup import setup_logging


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subdomain", required=True, help="iSupplies tenant subdomain (e.g. pagni)")
    ap.add_argument("--name", default=None, help="Display name (defaults to subdomain)")
    ap.add_argument("--listing", choices=["active", "completed"], default="active")
    ap.add_argument("--max-pages", type=int, default=2)
    ap.add_argument("--detail", default=None, help="Fetch one detail page by competition id")
    ap.add_argument("--no-persist", action="store_true", help="Skip Mongo + Chroma writes")
    ap.add_argument("--no-index", action="store_true", help="Skip Chroma index step")
    args = ap.parse_args()

    setup_logging()
    auth = IsuppliesAuthority(
        subdomain=args.subdomain,
        official_name=args.name or args.subdomain,
    )

    if args.detail:
        detail = await fetch_detail(auth, args.detail)
        print(json.dumps(detail, ensure_ascii=False, indent=2, default=str))
        await close_all_clients()
        return

    tenders = await list_tenders(
        auth, listing_kind=args.listing, max_pages=args.max_pages
    )
    print(f"\n=== {len(tenders)} tenders discovered ===\n")
    for i, t in enumerate(tenders[:5], 1):
        print(f"[{i}] {t.title[:90]!r}")
        print(f"     id={t.source_id}  bid_end={t.deadline}  url={t.url}")
    if len(tenders) > 5:
        print(f"... and {len(tenders) - 5} more")

    if args.no_persist:
        await close_all_clients()
        return

    stats = await tender_repo.bulk_upsert_tenders(tenders)
    print(f"\nMongo: inserted={stats['inserted']} updated={stats['updated']}")

    if not args.no_index and tenders:
        n = index_tenders(tenders)
        print(f"Chroma: indexed {n}")

    await close_all_clients()
    await close_client()
    logger.info("done")


if __name__ == "__main__":
    asyncio.run(main())
