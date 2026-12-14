"""Probe each contracting authority's iSupplies subdomain and toggle
`isupplies.enabled` based on whether the public listing endpoint responds.

Usage::

    python -m scripts.bootstrap_registry
    python -m scripts.bootstrap_registry --dry-run
"""
from __future__ import annotations

import argparse
import asyncio

import httpx
from loguru import logger

from backend.config import get_settings
from backend.core.crawler.http import close_all_clients
from backend.db.mongo import close_client, get_db
from backend.logging_setup import setup_logging


async def _probe(subdomain: str) -> bool:
    settings = get_settings()
    url = f"https://{subdomain}.isupplies.gr/competitions/micro/active"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=8.0),
            follow_redirects=True,
            headers={"User-Agent": settings.crawler_user_agent},
        ) as client:
            r = await client.get(url)
            return r.status_code == 200 and "active_competitions" in r.text
    except Exception as e:
        logger.debug("probe {} failed: {}", subdomain, e)
        return False


async def main(dry_run: bool = False) -> None:
    setup_logging()
    db = get_db()
    cursor = db.contracting_authorities.find(
        {"isupplies.subdomain": {"$ne": None}}, projection={"official_name": 1, "isupplies": 1}
    )
    docs = [d async for d in cursor]
    logger.info("probing {} authorities with isupplies subdomain", len(docs))

    sem = asyncio.Semaphore(8)
    enabled_now: list[tuple[str, str]] = []
    disabled_now: list[tuple[str, str]] = []

    async def _check(doc: dict) -> None:
        sub = doc["isupplies"]["subdomain"]
        async with sem:
            ok = await _probe(sub)
        if ok:
            enabled_now.append((doc["official_name"], sub))
        else:
            disabled_now.append((doc["official_name"], sub))
        if not dry_run:
            await db.contracting_authorities.update_one(
                {"_id": doc["_id"]},
                {"$set": {"isupplies.enabled": ok, "updated_at": __import__("datetime").datetime.utcnow()}},
            )

    await asyncio.gather(*[_check(d) for d in docs])

    logger.info("✓ enabled : {}", len(enabled_now))
    for name, sub in enabled_now:
        print(f"  + {sub:20s}  {name}")
    logger.info("✗ disabled: {}", len(disabled_now))
    for name, sub in disabled_now:
        print(f"  - {sub:20s}  {name}")

    await close_all_clients()
    await close_client()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    asyncio.run(main(dry_run=args.dry_run))
