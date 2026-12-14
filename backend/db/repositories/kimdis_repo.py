"""Repositories for ΚΗΜΔΗΣ Open Data records (contracts / payments / auctions)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from backend.db.mongo import get_db

CONTRACTS = "kimdis_contracts"
PAYMENTS = "kimdis_payments"
AUCTIONS = "kimdis_auctions"
NOTICES = "kimdis_notices"
SYNC_STATE = "kimdis_sync_state"

_TOP_LEVEL_NUMERIC = (
    "inserted",
    "updated",
    "fetched",
    "normalized",
    "windows_done",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _bulk_upsert(collection: str, docs: list[dict[str, Any]]) -> dict[str, int | list[str]]:
    """Upsert keyed on ADAM; preserve created_at, bump updated_at.

    Επιστρέφει και τα adams που ΠΡΑΓΜΑΤΙΚΑ άλλαξαν (inserted ή updated) —
    για να ξέρει ο caller τι χρειάζεται downstream sync.
    """
    if not docs:
        return {"inserted": 0, "updated": 0, "changed_adams": []}
    db = get_db()
    inserted = 0
    updated = 0
    changed: list[str] = []
    for doc in docs:
        adam = doc.get("adam")
        if not adam:
            continue
        created_at = doc.get("created_at") or _now()
        fetched_at = doc.get("fetched_at") or _now()
        # Το fetched_at ΔΕΝ μπαίνει στο $set: αν τίποτα ουσιαστικό δεν
        # άλλαξε, το modified_count μένει 0 και το adam ΔΕΝ σημαδεύεται
        # changed (αποφεύγουμε re-embed 5.000 tenders κάθε κύκλο).
        set_doc = {
            k: v for k, v in doc.items()
            if k not in {"fetched_at", "updated_at"}
        }
        res = await db[collection].update_one(
            {"adam": adam},
            {"$set": set_doc,
             "$setOnInsert": {"created_at": created_at,
                              "fetched_at": fetched_at,
                              "updated_at": _now()}},
            upsert=True,
        )
        if res.upserted_id is not None:
            inserted += 1
            changed.append(adam)
        elif res.modified_count:
            await db[collection].update_one(
                {"adam": adam},
                {"$set": {"fetched_at": fetched_at,
                          "updated_at": _now()}},
            )
            updated += 1
            changed.append(adam)
        else:
            await db[collection].update_one(
                {"adam": adam}, {"$set": {"fetched_at": fetched_at}}
            )
    return {"inserted": inserted, "updated": updated, "changed_adams": changed}


async def upsert_contracts(docs: list[dict[str, Any]]) -> dict[str, int]:
    return await _bulk_upsert(CONTRACTS, docs)


async def upsert_payments(docs: list[dict[str, Any]]) -> dict[str, int]:
    return await _bulk_upsert(PAYMENTS, docs)


async def upsert_auctions(docs: list[dict[str, Any]]) -> dict[str, int]:
    return await _bulk_upsert(AUCTIONS, docs)


async def upsert_notices(docs: list[dict[str, Any]]) -> dict[str, int]:
    return await _bulk_upsert(NOTICES, docs)


# ── Resumable sync state ─────────────────────────────────────────────────────

async def get_sync_state(kind: str, key: str) -> dict[str, Any] | None:
    return await get_db()[SYNC_STATE].find_one({"kind": kind, "key": key})


async def set_sync_state(kind: str, key: str, data: dict[str, Any]) -> None:
    db = get_db()
    await db[SYNC_STATE].update_one(
        {"kind": kind, "key": key},
        {"$set": {**data, "updated_at": _now()},
         "$setOnInsert": {"kind": kind, "key": key, "created_at": _now()}},
        upsert=True,
    )


async def count_active_contracts() -> int:
    return await get_db()[CONTRACTS].count_documents(
        {"cancelled": False, "computed_expiry": {"$gte": _now()}}
    )


async def contracts_expiring_between(
    start: datetime, end: datetime, *, limit: int = 500
) -> list[dict[str, Any]]:
    cursor = (
        get_db()[CONTRACTS]
        .find({"cancelled": False, "computed_expiry": {"$gte": start, "$lt": end}})
        .sort("computed_expiry", 1)
        .limit(limit)
    )
    return [d async for d in cursor]
