"""Regenerate cached Compliance Matrix — ένας χρήστης ή ΟΛΟΙ (νυχτερινό sweep).

Χρήση:
    python -m scripts.refresh_compliance_reports --email demo@spacehellas.gr --limit 20
    python -m scripts.refresh_compliance_reports --all
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.core.agents.service import (  # noqa: E402
    get_or_create_bid_no_bid_decision,
    get_or_create_compliance_matrix,
)
from backend.db.mongo import close_client, get_db  # noqa: E402


async def run(email: str, limit: int) -> None:
    db = get_db()
    user = await db.users.find_one({"email": email.lower()}, {"_id": 1})
    if not user:
        raise SystemExit(f"Δεν βρέθηκε χρήστης: {email}")
    uid = user["_id"]
    matches = await db.matches.find(
        {"user_id": uid, "product_deleted_at": None},
        {"tender_id": 1, "_id": 0},
    ).sort("matched_at", -1).limit(limit).to_list(limit)
    tender_ids: list = []
    for m in matches:
        tid = m.get("tender_id")
        if tid is not None and tid not in tender_ids:
            tender_ids.append(tid)

    done = 0
    failed = 0
    for tid in tender_ids:
        try:
            rep = await get_or_create_compliance_matrix(str(tid), user_id=uid, force=True)
            payload = (rep or {}).get("payload") or {}
            try:
                await get_or_create_bid_no_bid_decision(str(tid), user_id=uid, force=True)
            except Exception as exc:  # noqa: BLE001
                print(f"    (bid refresh skipped: {exc})")
            print(f"  ✓ {tid} | {payload.get('overall_status')} "
                  f"missing={payload.get('requirements_missing')} "
                  f"review={payload.get('requirements_needing_review')}")
            done += 1
        except Exception as exc:  # noqa: BLE001
            print(f"  ✗ {tid} | {exc}")
            failed += 1
    print(f"refresh done: {done} ok, {failed} failed, {len(tender_ids)} tenders ({email})")
    await close_client()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", default=None)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--all", action="store_true",
                        help="Νυχτερινό sweep για ΟΛΟΥΣ τους ενεργούς πελάτες")
    args = parser.parse_args()
    if args.all:
        async def _all() -> None:
            from backend.core.agents.compliance_refresh import sweep_compliance_refresh

            stats = await sweep_compliance_refresh()
            print(stats)
            await close_client()

        asyncio.run(_all())
        return
    if not args.email:
        parser.error("Δώσε --email ή --all")
    asyncio.run(run(args.email, args.limit))


if __name__ == "__main__":
    main()
