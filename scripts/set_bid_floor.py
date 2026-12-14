"""Ορισμός/καθαρισμός enterprise floor (κατώτατη αξία έργου) ανά χρήστη.

Χρήση:
    python -m scripts.set_bid_floor --email demo@spacehellas.gr --floor 500000
    python -m scripts.set_bid_floor --email demo@novaict.gr --floor 500000
    python -m scripts.set_bid_floor --email x@y.gr --clear
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.db.mongo import close_client, get_db  # noqa: E402
from backend.models.base import utcnow  # noqa: E402


async def run(email: str, floor: float | None) -> None:
    db = get_db()
    doc = await db["users"].find_one({"email": email.lower()}, {"_id": 1, "company_name": 1})
    if not doc:
        raise SystemExit(f"Δεν βρέθηκε χρήστης: {email}")
    await db["users"].update_one(
        {"_id": doc["_id"]},
        {"$set": {"min_contract_value_eur": floor, "updated_at": utcnow()}},
    )
    print(f"{email} ({doc.get('company_name')}): min_contract_value_eur = {floor}")
    await close_client()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", required=True)
    parser.add_argument("--floor", type=float, default=None)
    parser.add_argument("--clear", action="store_true")
    args = parser.parse_args()
    floor = None if args.clear else args.floor
    if not args.clear and floor is None:
        parser.error("Δώσε --floor ή --clear")
    asyncio.run(run(args.email, floor))


if __name__ == "__main__":
    main()
