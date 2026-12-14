"""Migration: ταξινόμηση catalog entries σε product/service (Φ2.2).

Αλλάζει το πεδίο kind όπου το «Υπηρεσίες/Συντήρηση/Υποστήριξη…» μπήκε ως
προϊόν πριν το kind, και ενημερώνει τα product_kind snapshots στα matches.

Χρήση:
    python -m scripts.classify_catalog_services            # εφαρμογή
    python -m scripts.classify_catalog_services --dry-run  # μόνο αναφορά
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

from backend.core.catalog_kind import classify_kind
from backend.db.mongo import close_client, get_db


async def run(dry_run: bool) -> None:
    db = get_db()
    reclassified = 0
    scanned = 0
    changed_products: dict = {}
    async for product in db.catalogs.find(
        {}, {"_id": 1, "user_id": 1, "name": 1, "category": 1, "ai_generated_cpv": 1, "kind": 1}
    ):
        scanned += 1
        kind = classify_kind(
            name=product.get("name"),
            category=product.get("category"),
            cpv_codes=product.get("ai_generated_cpv") or [],
        )
        if kind != (product.get("kind") or "product"):
            reclassified += 1
            if reclassified <= 20:
                logger.info("→ {} : {}", kind, (product.get("name") or "")[:70])
            if not dry_run:
                await db.catalogs.update_one(
                    {"_id": product["_id"]}, {"$set": {"kind": kind}}
                )
                changed_products[product["_id"]] = kind
    if not dry_run and changed_products:
        by_kind: dict[str, list] = {}
        for pid, kind in changed_products.items():
            by_kind.setdefault(kind, []).append(pid)
        updated_matches = 0
        for kind, ids in by_kind.items():
            res = await db.matches.update_many(
                {"product_id": {"$in": ids}}, {"$set": {"product_kind": kind}}
            )
            updated_matches += int(res.modified_count or 0)
        logger.info("matches snapshots updated: {}", updated_matches)
    logger.info(
        "classify done: scanned={} reclassified={} dry_run={}", scanned, reclassified, dry_run
    )


async def _main(dry_run: bool) -> None:
    try:
        await run(dry_run)
    finally:
        await close_client()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    asyncio.run(_main(args.dry_run))


if __name__ == "__main__":
    main()
