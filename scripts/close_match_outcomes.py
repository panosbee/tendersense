"""Backfill: auto-outcome closer (ΑΦΜ χρήστη × συμβάσεις ΚΗΜΔΗΣ).

    python scripts/close_match_outcomes.py --dry-run
    python scripts/close_match_outcomes.py --apply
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
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            return


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="γράφει στη Mongo")
    args = parser.parse_args()

    _load_env()
    from motor.motor_asyncio import AsyncIOMotorClient

    from backend.core.company_bi.outcomes import close_outcomes_all

    db = AsyncIOMotorClient(os.environ["MONGO_URI"])[
        os.environ.get("MONGO_DB_NAME", "tendersense")]
    stats = await close_outcomes_all(db, apply=args.apply)
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] {stats}")


if __name__ == "__main__":
    asyncio.run(main())
