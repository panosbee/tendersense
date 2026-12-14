"""Build the additive ``chain_edges`` materialized view.

Default is a dry run. It never modifies source collections.

  python scripts/build_chain_edges.py --tender-id <id> --dry-run
  python scripts/build_chain_edges.py --tender-id <id> --apply
  python scripts/build_chain_edges.py --limit 100 --apply
  python scripts/build_chain_edges.py --verify <tender_id>
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger  # noqa: E402


def _since(value: str | None):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise SystemExit(f"invalid --since value: {value}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--tender-id", action="append", default=[])
    parser.add_argument("--since", default=None)
    parser.add_argument("--active-only", action="store_true")
    parser.add_argument("--historical", action="store_true")
    parser.add_argument("--dry-run", action="store_true", default=False)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--verify", default=None)
    args = parser.parse_args()
    if args.historical and args.active_only:
        raise SystemExit("--historical and --active-only are mutually exclusive")

    from backend.core.investsense.chain_edges import (
        build_chain_edges,
        build_for_tender,
        build_historical_chain_edges,
        verify_tender,
    )
    from backend.db.mongo import close_client, get_db

    db = get_db()
    try:
        if args.verify:
            logger.info("chain_edges verify {}", args.verify)
            print(json.dumps(await verify_tender(db, args.verify),
                             ensure_ascii=False, indent=2, default=str))
            return
        dry = not args.apply
        if args.tender_id:
            for tid in args.tender_id:
                logger.info("chain_edges tender {} dry_run={}", tid, dry)
                print(json.dumps(
                    await build_for_tender(db, tid, dry_run=dry),
                    ensure_ascii=False, indent=2, default=str))
            return
        if args.historical:
            logger.info("chain_edges historical limit={} dry_run={}",
                        args.limit, dry)
            print(json.dumps(
                await build_historical_chain_edges(
                    db, limit=args.limit, dry_run=dry),
                ensure_ascii=False, indent=2, default=str))
            return
        logger.info("chain_edges batch limit={} dry_run={}", args.limit, dry)
        print(json.dumps(
            await build_chain_edges(
                db, limit=args.limit, dry_run=dry,
                since=_since(args.since),
                active_only=args.active_only),
            ensure_ascii=False, indent=2, default=str))
    finally:
        await close_client()


if __name__ == "__main__":
    asyncio.run(main())
