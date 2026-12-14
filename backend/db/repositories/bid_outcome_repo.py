"""bid_outcomes — ο παρονομαστής του σφονδύλου.

Το ΚΗΜΔΗΣ δημοσιεύει μόνο νικητές. Οι ΗΤΤΗΜΕΝΕΣ προσφορές είναι το
πολυτιμότερο dataset του προϊόντος και παράγεται ΜΟΝΟ από τους πελάτες.
Κάθε καταχώριση ξεκλειδώνει το benchmark της κατηγορίας (ρήτη ανταλλαγή).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db

COLLECTION = "bid_outcomes"
REAL_OUTCOMES_FILTER = {"demo": {"$ne": True}}


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("user_id", 1), ("match_id", 1)], unique=True)
    await db[COLLECTION].create_index([("cpv6", 1), ("submitted_at", -1)])
    await db[COLLECTION].create_index([("submitted_at", -1)])


async def upsert_outcome(
    *,
    user_id: ObjectId,
    match_id: ObjectId,
    tender_adam: str | None,
    tender_id: ObjectId | None,
    cpv6: str | None,
    authority_name: str | None,
    our_price: float | None,
    winner_price: float | None,
    won: bool,
    features: dict[str, Any] | None = None,
) -> dict[str, Any]:
    db = get_db()
    now = _now()
    doc = {
        "user_id": user_id,
        "match_id": match_id,
        "tender_adam": tender_adam,
        "tender_id": tender_id,
        "cpv6": cpv6,
        "authority_name": authority_name,
        "our_price": our_price,
        "winner_price": winner_price,
        "won": won,
        "features": features or {},
        "updated_at": now,
    }
    await db[COLLECTION].update_one(
        {"user_id": user_id, "match_id": match_id},
        {"$set": doc, "$setOnInsert": {"submitted_at": now}},
        upsert=True,
    )
    return doc


async def count_for_user(user_id: ObjectId) -> int:
    return await get_db()[COLLECTION].count_documents(
        {"user_id": user_id, **REAL_OUTCOMES_FILTER})


async def benchmark_for_cpv(cpv6: str, *, exclude_user: ObjectId) -> dict[str, Any]:
    """Benchmark κατηγορίας: στατιστικά από τα outcomes ΟΛΩΝ των χρηστών
    εκτός του ιδίου (για να μην βλέπει το δικό του δείγμα μέσα στον μέσο)."""
    db = get_db()
    q = {"cpv6": cpv6, "user_id": {"$ne": exclude_user},
         **REAL_OUTCOMES_FILTER}
    docs = await db[COLLECTION].find(q).to_list(None)
    n = len(docs)
    if n < 5:
        return {"cpv6": cpv6, "n": n, "insufficient": True}
    wins = sum(1 for d in docs if d.get("won"))
    our_prices = [d.get("our_price") for d in docs if d.get("our_price") is not None]
    winner_prices = [d.get("winner_price") for d in docs if d.get("winner_price") is not None]

    def _median(values: list[float]) -> float | None:
        if not values:
            return None
        s = sorted(values)
        mid = len(s) // 2
        return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2

    return {
        "cpv6": cpv6,
        "n": n,
        "insufficient": False,
        "win_rate": round(wins / n, 3),
        "median_our_price": round(_median(our_prices), 2) if our_prices else None,
        "median_winner_price": round(_median(winner_prices), 2) if winner_prices else None,
    }
