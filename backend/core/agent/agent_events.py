"""Agent events — ο σκελετός του «Πράκτορα Πελάτη».

Τρία επίπεδα πρότασης (όραμα Αύγουστος 2026):
- OBSERVATION: μετρήσιμο από δικά μας δεδομένα → ΑΠΑΙΤΕΙ ≥1 ΑΔΑΜ
- CONTEXT: εξωτερική πηγή → ΑΠΑΙΤΕΙ URL
- HYPOTHESIS: υπόθεση → ΑΠΑΙΤΕΙ ορίζοντα + confidence

Το validation είναι SERVER-SIDE — ό,τι δεν περνάει ΔΕΝ φτάνει στο UI.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.db.mongo import get_db

COLLECTION = "agent_events"

LEVELS = ("observation", "context", "hypothesis")


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("user_id", 1), ("created_at", -1)])
    # Dedup: ένα γεγονός ανά (χρήστης, είδος, tender) — το ίδιο match δεν
    # ξαναειδοποιεί.
    await db[COLLECTION].create_index(
        [("user_id", 1), ("kind", 1), ("tender_id", 1)], unique=True,
        partialFilterExpression={"tender_id": {"$type": "objectId"}},
    )
    # Dedup ανά dedup_key (Scout: ένα event ανά item, όχι ανά μέρα).
    await db[COLLECTION].create_index(
        [("user_id", 1), ("kind", 1), ("dedup_key", 1)], unique=True,
        partialFilterExpression={"dedup_key": {"$type": "string"}},
    )


def validate_claim(claim: dict[str, Any]) -> bool:
    """Το φίλτρο ποιότητας του πράκτορα — κώδικας, όχι prompt."""
    level = claim.get("level")
    evidence = claim.get("evidence") or []
    if level == "observation":
        return any(isinstance(e, dict) and e.get("type") == "adam" and e.get("ref") for e in evidence)
    if level == "context":
        return any(isinstance(e, dict) and e.get("type") == "url" and e.get("ref") for e in evidence)
    if level == "hypothesis":
        return bool(claim.get("horizon_days")) and claim.get("confidence") is not None
    return False


async def create_event(
    *,
    user_id: ObjectId,
    kind: str,
    level: str,
    text: str,
    evidence: list[dict[str, str]] | None = None,
    confidence: float | None = None,
    horizon_days: int | None = None,
    tender_id: ObjectId | None = None,
    match_id: ObjectId | None = None,
    charts: list[dict[str, Any]] | None = None,
    dedup_key: str | None = None,
) -> bool:
    """Δημιουργεί event ΜΟΝΟ αν περνάει το validation + δεν υπάρχει ήδη.

    ``dedup_key``: σταθερό κλειδί item (π.χ. Scout «signal:ada») — ένα event
    ανά item, ανεξάρτητα από tender_id.
    """
    if level not in LEVELS:
        logger.warning("agent event rejected: unknown level {}", level)
        return False
    claim = {
        "level": level,
        "text": text,
        "evidence": evidence or [],
        "confidence": confidence,
        "horizon_days": horizon_days,
    }
    if not validate_claim(claim):
        logger.warning("agent event rejected by validation: kind={} level={}", kind, level)
        return False
    db = get_db()
    now = _now()
    doc = {
        "user_id": user_id,
        "kind": kind,
        "level": level,
        "text": text,
        "evidence": evidence or [],
        "confidence": confidence,
        "horizon_days": horizon_days,
        "tender_id": tender_id,
        "match_id": match_id,
        "dedup_key": dedup_key,
        "charts": charts or [],
        "created_at": now,
        "seen_at": None,
    }
    if tender_id is not None:
        # Events δεμένα με tender: ένα ανά (χρήστης, είδος, tender) για πάντα.
        dedup = {"user_id": user_id, "kind": kind, "tender_id": tender_id}
    elif dedup_key:
        # Item-scoped events (Scout): ένα ανά (χρήστης, είδος, item) για πάντα.
        dedup = {"user_id": user_id, "kind": kind, "dedup_key": dedup_key}
    else:
        # Daily events (market pulse, hypotheses χωρίς tender): ένα ανά
        # ΗΜΕΡΑ. ΦΙΞ 15/9 — πριν, το dedup ήταν μόνιμο (tender_id=None)
        # και το ίδιο brief έμενε sticky για πάντα («32.8%» επί 20 μέρες).
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        dedup = {"user_id": user_id, "kind": kind, "tender_id": None,
                 "created_at": {"$gte": day_start}}
    try:
        res = await db[COLLECTION].update_one(
            dedup, {"$setOnInsert": doc}, upsert=True)
        return bool(res.upserted_id)  # True ΜΟΝΟ όταν όντως γράφτηκε
    except Exception as exc:  # noqa: BLE001
        # duplicate key → υπάρχει ήδη
        logger.debug("agent event dedup: {}", exc)
        return False


async def list_for_user(user_id: ObjectId, *, limit: int = 30) -> list[dict[str, Any]]:
    db = get_db()
    docs = (
        await db[COLLECTION]
        .find({"user_id": user_id})
        .sort("created_at", -1)
        .limit(limit)
        .to_list(None)
    )
    out = []
    for d in docs:
        d["id"] = str(d.pop("_id"))
        for key in ("user_id", "tender_id", "match_id"):
            if isinstance(d.get(key), ObjectId):
                d[key] = str(d[key])
        out.append(d)
    return out


async def unseen_count(user_id: ObjectId) -> int:
    return await get_db()[COLLECTION].count_documents(
        {"user_id": user_id, "seen_at": None}
    )


async def mark_all_seen(user_id: ObjectId) -> None:
    await get_db()[COLLECTION].update_many(
        {"user_id": user_id, "seen_at": None},
        {"$set": {"seen_at": _now()}},
    )


async def sweep_deadline_triggers() -> int:
    """Ντετερμινιστικός trigger: matches με deadline στις επόμενες 1-7
    μέρες που δεν έχουν ήδη event «deadline_7d»."""
    db = get_db()
    now = _now()
    horizon = now + timedelta(days=7)
    cursor = db.matches.find(
        {
            "tender_deadline": {"$gte": now, "$lte": horizon},
            "user_status": {"$nin": ["won", "lost", "dismissed"]},
        },
        {"user_id": 1, "tender_id": 1, "tender_source_id": 1, "tender_title": 1,
         "tender_deadline": 1, "product_sku": 1, "score": 1},
    )
    created = 0
    async for m in cursor:
        adam = m.get("tender_source_id")
        if not adam:
            continue
        days = (m["tender_deadline"] - now).days
        ok = await create_event(
            user_id=m["user_id"],
            kind="deadline_7d",
            level="observation",
            text=(
                f"⏰ Ο διαγωνισμός «{(m.get('tender_title') or '')[:80]}» "
                f"λήγει σε {max(days, 0)} ημέρες — το match {m.get('product_sku')} "
                f"έχει score {round(float(m.get('score') or 0) * 100)}%."
            ),
            evidence=[{"type": "adam", "ref": adam}],
            tender_id=m["tender_id"],
            match_id=m["_id"],
        )
        if ok:
            created += 1
    if created:
        logger.info("agent events: {} deadline_7d triggers", created)
    return created
