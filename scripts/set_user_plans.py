"""Migration: θέτει πλάνο σε υπάρχοντες χρήστες (πιλοτική φάση).

Προεπιλογή: enterprise για όλους όσους δεν έχουν plan — ώστε demos
(Nova/Space Hellas/φορείς) και ενεργοί πελάτες να μη χάσουν τίποτα μέχρι
να υπογραφούν συμβόλαια. Idempotent.

    python scripts/set_user_plans.py --dry-run
    python scripts/set_user_plans.py                 # enterprise σε όσους δεν έχουν
    python scripts/set_user_plans.py --plan pro --emails a@b.c,d@e.f
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.core.billing.plans import PLANS  # noqa: E402


def _load_env() -> None:
    env = Path("/var/www/tendersense/.env")
    if not env.exists():
        env = REPO_ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", default="enterprise", choices=sorted(PLANS))
    parser.add_argument("--emails", default=None,
                        help="Comma-separated emails — αλλιώς όλοι χωρίς plan")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    _load_env()
    from motor.motor_asyncio import AsyncIOMotorClient

    db = AsyncIOMotorClient(os.environ["MONGO_URI"])[
        os.environ.get("MONGO_DB_NAME", "tendersense")]

    query: dict = {"$or": [{"plan": None}, {"plan": ""}]}
    if args.emails:
        emails = [e.strip() for e in args.emails.split(",") if e.strip()]
        query = {"email": {"$in": emails}}
        print(f"Targets: {len(emails)} emails (χωρίς plan filter)")

    docs = [d async for d in db.users.find(query, {"email": 1, "plan": 1, "license_status": 1})]
    print(f"Users προς ενημέρωση: {len(docs)}")
    for d in docs:
        print("  -", d.get("email"), "| τρέχον plan:", d.get("plan"),
              "| license:", d.get("license_status"))
    if args.dry_run or not docs:
        print("dry-run — καμία αλλαγή" if args.dry_run else "τίποτα να αλλάξει")
        return
    ids = [d["_id"] for d in docs]
    res = await db.users.update_many({"_id": {"$in": ids}},
                                     {"$set": {"plan": args.plan}})
    print(f"Ενημερώθηκαν: {res.modified_count} χρήστες -> plan={args.plan}")


if __name__ == "__main__":
    asyncio.run(main())
