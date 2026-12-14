"""DB-backed leases — σωστά locks και με ΠΟΛΛΑΠΛΟΥΣ workers.

Τα in-process locks δεν αρκούν: το web τρέχει 3 uvicorn workers, άρα δύο
requests μπορούν να ξεκινήσουν το ίδιο rematch/agent σε διαφορετικές
διεργασίες. Τα leases ζουν στη Mongo με TTL — αν μια διεργασία «σκάσει»,
το lease λήγει και ξαναπαίρνεται αυτόματα.
"""
from __future__ import annotations

import socket
import uuid
from datetime import datetime, timedelta, timezone

from loguru import logger

from backend.db.mongo import get_db

COLLECTION = "job_leases"


async def ensure_indexes() -> None:
    await get_db()[COLLECTION].create_index(
        [("namespace", 1), ("key", 1)], unique=True)
    await get_db()[COLLECTION].create_index("expires_at", expireAfterSeconds=0)


def make_owner(prefix: str) -> str:
    return f"{prefix}:{socket.gethostname()}:{uuid.uuid4().hex[:10]}"


async def acquire_lease(namespace: str, key: str, *, ttl_sec: int,
                        owner: str) -> bool:
    """True αν πήραμε το lease (νέο ή ληγμένο). False αν το κρατά άλλος."""
    db = get_db()
    now = datetime.now(timezone.utc)
    try:
        doc = await db[COLLECTION].find_one_and_update(
            {
                "namespace": namespace,
                "key": key,
                "$or": [{"expires_at": {"$lte": now}}, {"expires_at": None}],
            },
            {
                "$set": {
                    "namespace": namespace,
                    "key": key,
                    "owner": owner,
                    "expires_at": now + timedelta(seconds=max(30, ttl_sec)),
                    "updated_at": now,
                }
            },
            upsert=True,
            return_document=True,
        )
    except Exception as exc:  # noqa: BLE001 — DuplicateKey = κάποιος άλλος το πήρε
        logger.debug("lease acquire conflict {}:{}: {}", namespace, key, exc)
        return False
    if doc is None:
        return False
    current = doc.get("owner")
    return current == owner


async def release_lease(namespace: str, key: str, owner: str) -> None:
    try:
        await get_db()[COLLECTION].delete_one(
            {"namespace": namespace, "key": key, "owner": owner})
    except Exception as exc:  # noqa: BLE001
        logger.debug("lease release failed {}:{}: {}", namespace, key, exc)
