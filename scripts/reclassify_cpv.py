"""Bulk re-classify CPV codes for all catalog products of all users.

Loads every active CatalogProduct, builds a ProductDraft, runs suggest_cpv
with the fixed semantic-first ordering, then persists the new codes to Mongo.

Usage:
    python scripts/reclassify_cpv.py
    python scripts/reclassify_cpv.py --user-id 507f1f77bcf86cd799439011
    python scripts/reclassify_cpv.py --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.ingestion.cpv_suggester import suggest_cpv
from backend.db.mongo import close_client, get_db
from backend.models.catalog import CatalogProduct, ProductDraft

BATCH_SIZE = 8


def _product_to_draft(p: CatalogProduct) -> ProductDraft:
    return ProductDraft(
        sku=p.sku,
        name=p.name,
        category=p.category or "",
        manufacturer=p.manufacturer or "",
        description=p.description,
        technical_specs=p.technical_specs,
        ai_generated_synonyms=p.ai_generated_synonyms,
        ai_generated_keywords=p.ai_generated_keywords,
        ai_generated_cpv=p.ai_generated_cpv,
    )


async def reclassify(user_id_filter: ObjectId | None, dry_run: bool) -> None:
    db = get_db()
    settings = get_settings()

    query: dict = {"active": True}
    if user_id_filter:
        query["user_id"] = user_id_filter

    products: list[CatalogProduct] = []
    async for doc in db.catalogs.find(query):
        try:
            products.append(CatalogProduct.model_validate(doc))
        except Exception as exc:
            logger.warning("skip malformed doc {}: {}", doc.get("_id"), exc)

    logger.info("Loaded {} active products to reclassify", len(products))

    total_updated = 0
    total_cost = 0.0

    for start in range(0, len(products), BATCH_SIZE):
        batch_products = products[start: start + BATCH_SIZE]
        drafts = [_product_to_draft(p) for p in batch_products]

        result = await suggest_cpv(
            drafts,
            model=settings.llm_model_chat,
            llm_rerank=True,
            use_jina_rerank=True,
        )
        total_cost += result.total_cost_eur

        for draft, original in zip(result.enriched, batch_products):
            old_cpv = original.ai_generated_cpv
            new_cpv = draft.ai_generated_cpv
            if not new_cpv:
                logger.warning("sku={} — no CPV assigned, keeping old: {}", draft.sku, old_cpv)
                continue
            changed = set(new_cpv) != set(old_cpv)
            status = "CHANGED" if changed else "same"
            logger.info("sku={:20s} {} → {} [{}]", draft.sku, old_cpv, new_cpv, status)
            if changed and not dry_run:
                await db.catalogs.update_one(
                    {"user_id": original.user_id, "sku": original.sku},
                    {"$set": {"ai_generated_cpv": new_cpv}},
                )
                total_updated += 1

        logger.info(
            "Progress: {}/{} (cost so far: €{:.4f})",
            min(start + BATCH_SIZE, len(products)), len(products), total_cost,
        )

    logger.info(
        "Done. products={} updated={} dry_run={} total_cost=€{:.4f}",
        len(products), total_updated, dry_run, total_cost,
    )


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", help="Limit to a specific user ObjectId")
    parser.add_argument("--dry-run", action="store_true", help="Show changes without saving")
    args = parser.parse_args()

    uid = ObjectId(args.user_id) if args.user_id else None
    await reclassify(uid, args.dry_run)
    await close_client()


if __name__ == "__main__":
    asyncio.run(main())
