"""Backfill: ημερήσιο portfolio snapshot για όλους τους entitled χρήστες.

    python scripts/snapshot_opportunities.py
"""
from __future__ import annotations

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
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            return


async def main() -> None:
    _load_env()
    from motor.motor_asyncio import AsyncIOMotorClient

    from backend.core.company_bi.snapshots import snapshot_all

    db = AsyncIOMotorClient(os.environ["MONGO_URI"])[
        os.environ.get("MONGO_DB_NAME", "tendersense")]
    stats = await snapshot_all(db)
    print(f"[snapshot] {stats}")


if __name__ == "__main__":
    asyncio.run(main())
