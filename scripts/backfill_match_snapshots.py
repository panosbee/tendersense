"""Backfill snapshot πεδίων στα matches (Φ0.1 — advanced filters).

Για κάθε match που δεν έχει ακόμη τα νέα πεδία, γεμίζει από το συνδεδεμένο
tender: tender_cpv_codes, tender_authority_id, tender_region,
tender_contract_type. Idempotent — ασφαλές να ξανατρέξει.

Χρήση:
    python -m scripts.backfill_match_snapshots
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

from backend.core.geo.regions import region_from_organization
from backend.db.mongo import close_client, get_db


def _contract_type(meta: dict) -> str | None:
    meta = meta or {}
    for key in ("contract_type", "type_of_procedure", "procedure_type", "type"):
        value = meta.get(key)
        if value:
            return str(value)[:80]
    return None


async def run() -> int:
    db = get_db()
    query = {
        "$or": [
            {"tender_cpv_codes": {"$exists": False}},
            {"tender_region": {"$exists": False}},
            {"product_kind": {"$exists": False}},
        ]
    }
    updated = 0
    scanned = 0
    cache: dict = {}
    kind_cache: dict = {}
    cursor = db.matches.find(
        query, {"_id": 1, "tender_id": 1, "product_id": 1}
    ).batch_size(500)
    async for match in cursor:
        scanned += 1
        tender_id = match.get("tender_id")
        if tender_id is None:
            continue
        tender = cache.get(tender_id)
        if tender is None:
            tender = await db.tenders.find_one(
                {"_id": tender_id},
                {
                    "cpv_codes": 1,
                    "authority_name": 1,
                    "authority_id": 1,
                    "extra_metadata": 1,
                },
            ) or {}
            cache[tender_id] = tender
        if not tender:
            continue
        product_id = match.get("product_id")
        kind = "product"
        if product_id is not None:
            kind = kind_cache.get(product_id)
            if kind is None:
                pdoc = await db.catalogs.find_one({"_id": product_id}, {"kind": 1})
                kind = (pdoc or {}).get("kind") or "product"
                kind_cache[product_id] = kind
        await db.matches.update_one(
            {"_id": match["_id"]},
            {"$set": {
                "tender_cpv_codes": list(tender.get("cpv_codes") or []),
                "tender_authority_id": tender.get("authority_id"),
                "tender_region": region_from_organization(tender.get("authority_name")),
                "tender_contract_type": _contract_type(tender.get("extra_metadata") or {}),
                "product_kind": kind,
            }},
        )
        updated += 1
        if updated % 200 == 0:
            logger.info("match snapshots: scanned={} updated={}", scanned, updated)
    logger.info("match snapshots done: scanned={} updated={}", scanned, updated)
    return updated


async def _main() -> None:
    try:
        await run()
    finally:
        await close_client()


if __name__ == "__main__":
    asyncio.run(_main())
