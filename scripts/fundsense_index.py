"""FundSense semantic index — χειροκίνητο reindex (incremental).

    python scripts/fundsense_index.py
    python scripts/fundsense_index.py --force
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
    parser.add_argument("--force", action="store_true",
                        help="επαν-index όλων των εγγραφών")
    parser.add_argument("--max-docs", type=int, default=2500)
    args = parser.parse_args()

    _load_env()
    from motor.motor_asyncio import AsyncIOMotorClient

    from backend.core.fundsense.semantic import reindex

    client = AsyncIOMotorClient(os.environ["MONGO_URI"])
    db = client[os.environ.get("MONGO_DB_NAME", "tendersense")]
    result = await reindex(db, max_docs=args.max_docs, force=args.force)
    print(result)
    client.close()


if __name__ == "__main__":
    asyncio.run(main())
