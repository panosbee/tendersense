"""Seed Mongo with a starter list of Greek contracting authorities.

This is a curated bootstrap set covering the largest categories:
  - All 7 ΥΠΕ + major university hospitals
  - 13 περιφέρειες
  - Top municipalities by population
  - Key ministries & central public agencies

Designed to give Layer 1 (the crawler) immediate work. Extend by running the
auto-discovery scripts (planned Week 1+).
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from loguru import logger

from backend.db.mongo import close_client, get_db
from backend.models.authority import ContractingAuthority

SEED_FILE = Path(__file__).resolve().parent.parent / "data" / "contracting_authorities_seed.json"


async def main() -> None:
    if not SEED_FILE.exists():
        raise FileNotFoundError(f"Seed file not found: {SEED_FILE}")

    raw = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    db = get_db()
    inserted, updated = 0, 0
    for entry in raw:
        auth = ContractingAuthority(**entry)
        existing = await db.contracting_authorities.find_one({"official_name": auth.official_name})
        data = auth.to_mongo()
        if existing:
            await db.contracting_authorities.update_one({"_id": existing["_id"]}, {"$set": data})
            updated += 1
        else:
            await db.contracting_authorities.insert_one(data)
            inserted += 1

    logger.info("Seed complete: inserted={}, updated={}", inserted, updated)
    await close_client()


if __name__ == "__main__":
    asyncio.run(main())
