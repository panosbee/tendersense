"""Durable store κρίσεων σχετικότητας — ΜΙΑ αλήθεια για gates & Scout.

Αντικαθιστά τα επιμέρους caches (relevance_cache, twin_relevance) με έναν
πίνακα, ώστε:
- Ο Scout να προ-υπολογίζει και οι σελίδες να διαβάζουν έτοιμες κρίσεις
  χωρίς LLM στο request path.
- Να ξέρουμε ΠΟΤΕ κρίθηκε κάτι, με ποιο score/reason, και αν έχει
  ειδοποιηθεί ο χρήστης (notified_at) — χωρίς διπλο-ειδοποιήσεις.
- Το fingerprint να ακυρώνει την κρίση όταν αλλάξει το item ή ο κατάλογος.

Doc: {user_id, corpus, item_key, fingerprint, relevant, score, reason,
      model, source, first_seen, updated_at, notified_at, event_id}
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.db.mongo import get_db

COLLECTION = "relevance_verdicts"


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index(
        [("user_id", 1), ("corpus", 1), ("item_key", 1)], unique=True)
    await db[COLLECTION].create_index([("user_id", 1), ("relevant", 1), ("updated_at", -1)])


async def get_verdicts(
    user_id: Any,
    corpus: str,
    item_keys: list[str] | None = None,
    *,
    limit: int = 1000,
) -> dict[str, dict[str, Any]]:
    """Επιστρέφει {item_key: verdict} — για cache-hit στο request path."""
    db = get_db()
    q: dict[str, Any] = {"user_id": user_id, "corpus": corpus}
    if item_keys is not None:
        if not item_keys:
            return {}
        q["item_key"] = {"$in": item_keys}
    out: dict[str, dict[str, Any]] = {}
    cursor = db[COLLECTION].find(q).limit(limit)
    async for d in cursor:
        out[str(d.get("item_key"))] = d
    return out


async def record_verdicts(
    user_id: Any,
    corpus: str,
    verdicts: list[dict[str, Any]],
    *,
    source: str = "gate",
) -> int:
    """Upsert κρίσεων. Κάθε verdict: item_key, fingerprint, relevant, score, reason, model."""
    if not verdicts:
        return 0
    db = get_db()
    written = 0
    for v in verdicts:
        item_key = str(v.get("item_key") or "").strip()
        if not item_key:
            continue
        rel = v.get("relevant", None)
        await db[COLLECTION].update_one(
            {"user_id": user_id, "corpus": corpus, "item_key": item_key},
            {
                "$set": {
                    "fingerprint": v.get("fingerprint"),
                    "relevant": bool(rel) if isinstance(rel, bool) else None,
                    "score": float(v.get("score") or 0.0),
                    "reason": str(v.get("reason") or "")[:300],
                    "model": v.get("model"),
                    "source": source,
                    "updated_at": _now(),
                },
                "$setOnInsert": {
                    "user_id": user_id,
                    "corpus": corpus,
                    "item_key": item_key,
                    "first_seen": _now(),
                    "notified_at": None,
                    "event_id": None,
                },
            },
            upsert=True,
        )
        written += 1
    return written


async def mark_notified(
    user_id: Any,
    corpus: str,
    item_keys: list[str],
    *,
    event_ids: dict[str, Any] | None = None,
) -> int:
    """Σημειώνει push/event ώστε να μην ξαναειδοποιηθεί το ίδιο item."""
    if not item_keys:
        return 0
    db = get_db()
    res = await db[COLLECTION].update_many(
        {"user_id": user_id, "corpus": corpus, "item_key": {"$in": item_keys}},
        {"$set": {"notified_at": _now()}},
    )
    if event_ids:
        for key, eid in event_ids.items():
            await db[COLLECTION].update_one(
                {"user_id": user_id, "corpus": corpus, "item_key": key},
                {"$set": {"event_id": eid}})
    return int(res.modified_count)


async def recent_verdicts(
    user_id: Any,
    *,
    corpora: list[str] | None = None,
    relevant_only: bool = True,
    since: datetime | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Πρόσφατες κρίσεις — για «Σήμερα»/agent feed χωρίς lazy AI."""
    db = get_db()
    q: dict[str, Any] = {"user_id": user_id}
    if corpora:
        q["corpus"] = {"$in": corpora}
    if relevant_only:
        q["relevant"] = True
    if since is not None:
        q["updated_at"] = {"$gte": since}
    docs = await db[COLLECTION].find(q).sort("updated_at", -1).limit(limit).to_list(limit)
    for d in docs:
        d.pop("_id", None)
    return docs
