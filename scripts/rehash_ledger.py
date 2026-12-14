"""Rehash migration — ξαναχτίζει την αλυσίδα με UTC-normalized hashes.

Γιατί: events γραμμένα με non-UTC occurred_at (pandas Timestamps από τον
graph) είχαν hash πάνω στο τοπικό timezone string, ενώ η Mongo αποθηκεύει
UTC — το verify τα έβλεπε «σπασμένα». Εδώ ξανα-υπολογίζουμε prev+hash με
τον διορθωμένο κανόνα (UTC), στη σειρά (created_at, fingerprint).

Χρήση: σταμάτα τον scheduler, τρέξε το, ξεκίνα τον scheduler.
"""
import asyncio
from datetime import datetime, timezone

from backend.core.agent.event_ledger import _chain_hash
from backend.db.mongo import get_db


def _occ(d):
    v = d.get("occurred_at")
    if isinstance(v, datetime):
        if v.tzinfo is not None:
            v = v.astimezone(timezone.utc)
        else:
            v = v.replace(tzinfo=timezone.utc)
        return v.isoformat()
    return str(v or "")


async def main():
    db = get_db()
    docs = [d async for d in db["events"].find(
        {"hash": {"$exists": True}}).sort([("created_at", 1), ("fingerprint", 1)])]
    print("hashed events:", len(docs))
    prev = ""
    updated = 0
    for d in docs:
        h = _chain_hash(
            prev, str(d.get("fingerprint") or ""), _occ(d),
            str(d.get("entity") or ""), str(d.get("event_type") or ""),
            str(d.get("source") or ""),
            [str(r) for r in (d.get("refs") or [])], d.get("payload") or {})
        if h != str(d.get("hash") or "") or str(d.get("prev_hash") or "") != prev:
            await db["events"].update_one(
                {"_id": d["_id"]}, {"$set": {"prev_hash": prev, "hash": h}})
            updated += 1
        prev = h
    print("updated:", updated)

    from backend.core.agent.event_ledger import verify_ledger_integrity

    report = await verify_ledger_integrity()
    print("verify:", {k: report[k] for k in ("chain_events", "checked", "intact", "broken_at")})


asyncio.run(main())
