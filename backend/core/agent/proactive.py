"""🤖 Κάλχας Proactive — ο Κάλχας ψάχνει μόνος του (για ενεργούς χρήστες!).

ΑΡΧΙΤΕΚΤΟΝΙΚΗ (ΦΘΗΝΗ!): deterministic scan κάθε 30' → ΑΝ βρεθεί κάτι
αξιόλογο → digest doc (per user) → badge στο UI. ΜΗΔΕΝ LLM εδώ — το LLM
μιλάει ΜΕΤΑ, στο chat (με τα έτοιμα items — μηδέν κρυφά κόστη!).

No spam: unseen-digest skip + cooldown 2h + caps + score thresholds.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

_MIN_MATCH_SCORE = 0.55      # μόνο πραγματικά καλά matches!
_LOOKBACK_HOURS = 6          # τι «νέο» σημαίνει!
_COOLDOWN_HOURS = 2          # max 1 digest/2h ανά χρήστη!
_ACTIVE_HOURS = 12           # «ενεργός χρήστης» = login <12h!
_MAX_ITEMS = 5
_WELCOME_MAX = 3
_WELCOME_MIN_SCORE = 0.55


async def _active_users(db: Any) -> list[dict[str, Any]]:
    """Χρήστες με δραστηριότητα τις τελευταίες 12h (όχι admins!)."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=_ACTIVE_HOURS)
    out: list[dict[str, Any]] = []
    async for u in db["users"].find(
            {"last_login_at": {"$gte": cutoff}, "is_admin": {"$ne": True}},
            {"_id": 1, "email": 1, "company_name": 1,
             "kalchas_welcomed_at": 1}):
        out.append(u)
    return out


async def scan_user(db: Any, user: dict[str, Any]) -> list[dict[str, Any]]:
    """Deterministic scan: τι ΝΕΟ για αυτόν τον χρήστη (0 LLM!)."""
    items: list[dict[str, Any]] = []
    uid = user["_id"]
    cutoff = datetime.now(timezone.utc) - timedelta(hours=_LOOKBACK_HOURS)

    # 1) Νέα matches με καλό score!
    try:
        cursor = db["matches"].find(
            {"user_id": uid, "created_at": {"$gte": cutoff},
             "score": {"$gte": _MIN_MATCH_SCORE}},
            {"tender_id": 1, "tender_title": 1, "score": 1},
        ).sort("score", -1).limit(3)
        async for m in cursor:
            score = m.get("score") or 0
            items.append({
                "type": "match",
                "title": (m.get("tender_title") or "")[:140],
                "link": f"/tenders/{m.get('tender_id')}",
                "story": (f"🎯 Νέα αντιστοίχιση ({score:.0%}): "
                          f"{(m.get('tender_title') or '')[:120]}"),
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("[KalchasPro] matches scan failed: %s", exc)

    # 2) Dark alerts (V3 — priority_alerts kind=dark_signal!)
    try:
        cursor = db["priority_alerts"].find(
            {"user_id": uid, "kind": "dark_signal", "suppressed": {"$ne": True}},
            {"tender_id": 1, "payload": 1, "created_at": 1},
        ).sort("created_at", -1).limit(3)
        async for a in cursor:
            p = a.get("payload") or {}
            t = await db["tenders"].find_one(
                {"_id": a.get("tender_id")}, {"title": 1})
            title = ((t or {}).get("title") or "Έργο σου")[:90]
            items.append({
                "type": "dark",
                "title": title[:140],
                "link": p.get("url") or f"/tenders/{a.get('tender_id')}",
                "story": (f"🕵️ Νέο σήμα για «{title}»: "
                          f"{(p.get('summary') or '')[:140]} — "
                          "προς διερεύνηση!"),
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("[KalchasPro] dark alerts scan failed: %s", exc)

    return items[:_MAX_ITEMS]


async def _welcome_items(db: Any, user_id: Any) -> list[dict[str, Any]]:
    """Πρώτη ενεργοποίηση: κορυφαία τρέχοντα matches (όχι μόνο 6h)."""
    items: list[dict[str, Any]] = []
    try:
        cursor = db["matches"].find(
            {"user_id": user_id, "score": {"$gte": _WELCOME_MIN_SCORE},
             "product_deleted_at": None,
             "user_status": {"$nin": ["dismissed"]}},
            {"tender_id": 1, "tender_title": 1, "score": 1},
        ).sort("score", -1).limit(_WELCOME_MAX)
        async for m in cursor:
            score = m.get("score") or 0
            items.append({
                "type": "match",
                "title": (m.get("tender_title") or "")[:140],
                "link": f"/tenders/{m.get('tender_id')}",
                "story": (f"👋 Ο Κάλχας έψαξε για σένα — κορυφαίο match "
                          f"({score:.0%}): {(m.get('tender_title') or '')[:110]}"),
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("[KalchasPro] welcome scan failed: %s", exc)
    return items[:_WELCOME_MAX]


async def run_proactive_cycle() -> dict[str, Any]:
    """Ο κύκλος: ενεργοί χρήστες → scan → digest (αν αξίζει!)."""
    from backend.db.mongo import get_db

    db = get_db()
    users = await _active_users(db)
    digests = 0
    for u in users:
        try:
            # Skip: υπάρχει ΑΔΙΑΒΑΣΤΟ digest (δεν το είδε!) Ή cooldown!
            recent = await db["kalchas_digests"].find_one({
                "user_id": u["_id"],
                "$or": [
                    {"seen": False},
                    {"created_at": {"$gte": datetime.now(timezone.utc)
                                    - timedelta(hours=_COOLDOWN_HOURS)}},
                ]})
            if recent:
                continue
            items = await scan_user(db, u)
            kind = "digest"
            if not items and not u.get("kalchas_welcomed_at"):
                items = await _welcome_items(db, u["_id"])
                kind = "welcome"
            if not items:
                continue
            await db["kalchas_digests"].insert_one({
                "user_id": u["_id"],
                "created_at": datetime.now(timezone.utc),
                "items": items,
                "seen": False,
                "kind": kind,
            })
            if not u.get("kalchas_welcomed_at"):
                await db["users"].update_one(
                    {"_id": u["_id"]},
                    {"$set": {"kalchas_welcomed_at": datetime.now(timezone.utc)}})
            digests += 1
            logger.info("[KalchasPro] digest για {}: {} items",
                        u.get("email"), len(items))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[KalchasPro] user scan failed: %s", exc)
    return {"active_users": len(users), "digests": digests}
