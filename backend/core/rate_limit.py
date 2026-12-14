"""Distributed rate limiting — MongoDB fixed window (free, shared workers).

Γιατί: τα in-memory counters είναι per-process· με 12 gunicorn workers το
effective όριο πολλαπλασιάζεται. Εδώ το counter ζει στο Mongo (atomic
`$inc`), άρα όλοι οι workers βλέπουν το ίδιο όριο. Καθόλου Redis, καθόλου
νέο service. TTL index καθαρίζει τα παλιά buckets.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

COLLECTION = "rate_limits"
_INDEXED = False


async def _ensure_index(coll: Any) -> None:
    global _INDEXED
    if _INDEXED:
        return
    try:
        await coll.create_index("expires_at", expireAfterSeconds=0)
        _INDEXED = True
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.debug("rate_limits index skipped: {}", exc)


async def _inc(coll: Any, key: str, window_sec: int) -> int:
    now = time.time()
    bucket = int(now // max(1, window_sec))
    _id = f"{key}:{bucket}"
    expires = datetime.now(timezone.utc) + timedelta(seconds=window_sec * 2)
    try:
        doc = await coll.find_one_and_update(
            {"_id": _id},
            {"$inc": {"count": 1},
             "$setOnInsert": {"expires_at": expires}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        # Race στο upsert — το doc δημιουργήθηκε από άλλον worker.
        doc = await coll.find_one_and_update(
            {"_id": _id},
            {"$inc": {"count": 1}},
            return_document=ReturnDocument.AFTER,
        )
    return int((doc or {}).get("count") or 1)


async def check_default_rate_shared(
    key: str, limit: int | None, *, window_sec: int = 60,
) -> bool:
    """True όταν επιτρέπεται. Atomic σε όλους τους workers.

    Raise σε σφάλμα Mongo → ο caller κάνει fallback στο in-memory limiter.
    """
    if limit is None or limit <= 0:
        return True
    from backend.db.mongo import get_db

    coll = get_db()[COLLECTION]
    await _ensure_index(coll)
    count = await _inc(coll, key, window_sec)
    return count <= int(limit)


async def check_login_rate_shared(
    client_ip: str,
    email: str,
    *,
    ip_limit: int,
    email_limit: int = 10,
    ip_window_sec: int = 60,
    email_window_sec: int = 15 * 60,
) -> bool:
    """Login guard: per-IP attempts (60s) + per-email failures (15m)."""
    from backend.db.mongo import get_db

    coll = get_db()[COLLECTION]
    await _ensure_index(coll)
    # IP attempts: μετράμε κάθε απόπειρα.
    ip_count = await _inc(
        coll, f"login-ip:{client_ip}", ip_window_sec)
    if ip_count > max(1, ip_limit):
        return False
    # Email failures: μόνο αποτυχίες (γράφονται από record_login_failure_shared).
    if email:
        fail_key = f"login-fail:{email.lower()}"
        bucket = int(time.time() // max(1, email_window_sec))
        doc = await coll.find_one({"_id": f"{fail_key}:{bucket}"},
                                  {"count": 1})
        if int((doc or {}).get("count") or 0) >= max(1, email_limit):
            return False
    return True


async def record_login_failure_shared(
    email: str, *, window_sec: int = 15 * 60,
) -> None:
    from backend.db.mongo import get_db

    coll = get_db()[COLLECTION]
    await _ensure_index(coll)
    await _inc(coll, f"login-fail:{email.lower()}", window_sec)
