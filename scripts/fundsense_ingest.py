"""FundSense F8a — χειροκίνητο ingest πηγών.

    python scripts/fundsense_ingest.py --source eu_ft
    python scripts/fundsense_ingest.py --all --pages 2
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))


def _load_env() -> None:
    for env in (Path("/var/www/tendersense/.env"), REPO_ROOT / ".env"):
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(),
                                          value.strip().strip('"').strip("'"))
            return


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default=None,
                        help="eu_ft | elidek (default: όλες)")
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()

    _load_env()
    from motor.motor_asyncio import AsyncIOMotorClient

    from backend.core.fundsense.sources.runner import ingest_all, ingest_source

    client = AsyncIOMotorClient(os.environ["MONGO_URI"])
    db = client[os.environ.get("MONGO_DB_NAME", "tendersense")]
    if args.source and not args.all:
        result = await ingest_source(db, args.source, max_pages=args.pages)
        print(result)
    else:
        print(await ingest_all(db, max_pages=args.pages))
    client.close()


if __name__ == "__main__":
    asyncio.run(main())
