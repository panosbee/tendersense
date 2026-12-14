"""Build the additive unified graph edge ledger."""
from __future__ import annotations

import argparse
import asyncio
import json

from backend.core.graph.builder import DEFAULT_SOURCES, build_unified_graph
from backend.db.mongo import get_db


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sources", default=",".join(DEFAULT_SOURCES))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    out = await build_unified_graph(
        get_db(), sources=sources, limit=args.limit,
        rebuild=args.rebuild, dry_run=args.dry_run)
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())
