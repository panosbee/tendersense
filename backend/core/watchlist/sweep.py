"""Watchlist sweep — incremental κινήσεις για ό,τι ακολουθεί ο χρήστης.

Πηγές κινήσεων (ντετερμινιστικές, με evidence στην πηγή):
  - tenders:  νέα δημοσίευση φορέα / CPV (νέα εγγραφή στο corpus).
  - signals:  νέο dark signal που συνδέεται με watched οντότητα.
  - edges:    νέα σχέση του γράφου (PROCURES/FUNDED_BY/... — «ποιος
              κινήθηκε γύρω από αυτόν τον φορέα/εταιρεία»).

Incremental: watermark ανά πηγή (ObjectId). Ένα item ΔΕΝ ειδοποιεί για
ό,τι υπήρχε πριν το created_at του — μηδέν πλημμύρα στο add.

Dedup: το feed έχει unique (user_id, item_id, ref_key) — το upsert
εγγυάται «μία φορά» ακόμη και με διπλά sweeps/races.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.watchlist import matching as M
from backend.db.mongo import get_db
from backend.db.repositories import watchlist_repo as repo

STATE = "watchlist_state"
TENDERS_LIMIT = 2000
SIGNALS_LIMIT = 1500
EDGES_LIMIT = 5000


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Any) -> datetime:
    if isinstance(dt, datetime):
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    return datetime(1970, 1, 1, tzinfo=timezone.utc)


def _oid_dt(oid: Any) -> datetime:
    try:
        return oid.generation_time
    except Exception:  # noqa: BLE001 — custom _id?
        return datetime(1970, 1, 1, tzinfo=timezone.utc)


async def _watermark(db: Any, source: str) -> ObjectId:
    doc = await db[STATE].find_one({"_id": source})
    if doc and isinstance(doc.get("last_oid"), ObjectId):
        return doc["last_oid"]
    return ObjectId.from_datetime(_now() - timedelta(hours=1))


async def _save_watermark(db: Any, source: str, last: ObjectId) -> None:
    await db[STATE].update_one(
        {"_id": source},
        {"$set": {"last_oid": last, "updated_at": _now()}},
        upsert=True)


async def _fetch_tenders(db: Any, wm: ObjectId) -> list[dict[str, Any]]:
    rows = await db["tenders"].find(
        {"_id": {"$gt": wm}},
        {"title": 1, "authority_name": 1, "cpv_codes": 1, "deadline": 1,
         "source": 1, "source_id": 1, "published_at": 1, "created_at": 1,
         "estimated_value_eur": 1},
    ).sort("_id", 1).limit(TENDERS_LIMIT).to_list(length=TENDERS_LIMIT)
    for r in rows:
        r["_ts"] = _oid_dt(r["_id"])
    return rows


async def _fetch_signals(db: Any, wm: ObjectId) -> list[dict[str, Any]]:
    rows = await db["dark_signals_raw"].find(
        {"_id": {"$gt": wm}},
        {"linked_entities": 1, "sanitized_summary": 1, "text": 1,
         "source_type": 1, "collected_at": 1},
    ).sort("_id", 1).limit(SIGNALS_LIMIT).to_list(length=SIGNALS_LIMIT)
    for r in rows:
        r["_ts"] = _oid_dt(r["_id"])
    return rows


async def _fetch_edges(db: Any, wm: ObjectId) -> list[dict[str, Any]]:
    rows = await db["market_edges"].find(
        {"_id": {"$gt": wm}},
        {"src_normalized": 1, "dst_normalized": 1, "src_text": 1,
         "dst_text": 1, "src_canonical_name": 1, "dst_canonical": 1,
         "relation": 1, "doc_kind": 1, "source_id": 1, "doc_id": 1,
         "evidence_quote": 1, "confidence": 1, "extracted_at": 1},
    ).sort("_id", 1).limit(EDGES_LIMIT).to_list(length=EDGES_LIMIT)
    for r in rows:
        r["_ts"] = _oid_dt(r["_id"])
    return rows


async def _match_source(
    db: Any, items: list[dict[str, Any]], docs: list[dict[str, Any]],
    source: str, new_by_user: dict[str, list[dict[str, Any]]],
) -> int:
    """Match docs × items → feed upserts. Γυρίζει πλήθος ΝΕΩΝ entries."""
    created_new = 0
    for doc in docs:
        doc_dt = doc.get("_ts") or _oid_dt(doc.get("_id"))
        for item in items:
            if doc_dt <= _as_utc(item.get("created_at")):
                continue
            kind = item.get("kind") or ""
            key = item.get("key") or ""
            entry: dict[str, Any] | None = None
            if source == "tenders":
                if M.item_matches_tender(kind, key, doc):
                    entry = M.tender_entry(item, doc)
            elif source == "signals":
                matched = M.item_matches_signal(kind, key, doc)
                if matched:
                    entry = M.signal_entry(item, doc, matched)
            elif source == "edges":
                if M.item_matches_edge(kind, key, doc):
                    entry = M.edge_entry(item, doc)
            if entry is None:
                continue
            is_new = await repo.insert_feed_entry(
                user_id=item.get("user_id"), item_id=item.get("_id"),
                kind=kind, entry=entry)
            if is_new:
                created_new += 1
                bucket = new_by_user.setdefault(
                    str(item.get("user_id")), [])
                bucket.append({
                    "label": item.get("label"),
                    "kind": kind,
                    **entry,
                })
    return created_new


async def _notify_user(db: Any, uid_str: str, entries: list[dict[str, Any]]) -> bool:
    """Ένα digest ανά χρήστη — quiet hours + prefs σεβαστά, fail-open."""
    from backend.core.notifications.service import (
        _in_quiet_hours, _send_email, _send_telegram)
    from backend.config import get_settings

    try:
        uid = ObjectId(uid_str)
    except Exception:  # noqa: BLE001
        return False
    user = await db.users.find_one({"_id": uid})
    if not user or not user.get("active", True):
        return False
    prefs = user.get("notification_prefs") or {}
    if not prefs.get("enabled", True):
        return False
    if _in_quiet_hours(int(prefs.get("quiet_hours_start", 22)),
                       int(prefs.get("quiet_hours_end", 8))):
        return False

    s = get_settings()
    labels = []
    for e in entries:
        lbl = str(e.get("label") or "").strip()
        if lbl and lbl not in labels:
            labels.append(lbl)
    label = ", ".join(labels[:3]) or "Watchlist"
    kind = str(entries[0].get("kind") or "company")
    tg_text, subject, html = M.notification_texts(
        label, kind, entries, s.notifications_app_base_url)
    sent = False
    try:
        if (prefs.get("telegram_enabled") and s.telegram_bot_token
                and prefs.get("telegram_chat_id")):
            sent = await _send_telegram(
                s.telegram_bot_token, prefs["telegram_chat_id"], tg_text) or sent
        if prefs.get("email_enabled") and prefs.get("email_address"):
            sent = await _send_email(
                prefs["email_address"], subject, html, html) or sent
    except Exception as exc:  # noqa: BLE001 — το feed μένει in-app regardless
        logger.warning("watchlist notify failed for {}: {}", uid_str, exc)
    return sent


async def _sweep() -> dict[str, Any]:
    db = get_db()
    items = await repo.find_active_items_all_users()
    if not items:
        return {"items": 0, "new_entries": 0, "notified": 0}

    wm = {s: await _watermark(db, s)
          for s in ("tenders", "signals", "edges")}
    tenders = await _fetch_tenders(db, wm["tenders"])
    signals = await _fetch_signals(db, wm["signals"])
    edges = await _fetch_edges(db, wm["edges"])

    new_by_user: dict[str, list[dict[str, Any]]] = {}
    created = 0
    created += await _match_source(db, items, tenders, "tenders", new_by_user)
    created += await _match_source(db, items, signals, "signals", new_by_user)
    created += await _match_source(db, items, edges, "edges", new_by_user)

    if tenders:
        await _save_watermark(db, "tenders", tenders[-1]["_id"])
    if signals:
        await _save_watermark(db, "signals", signals[-1]["_id"])
    if edges:
        await _save_watermark(db, "edges", edges[-1]["_id"])

    notified = 0
    for uid_str, entries in new_by_user.items():
        # το feed μένει in-app ακόμη κι αν το push σιώπησε (quiet hours)
        if await _notify_user(db, uid_str, entries):
            notified += 1

    stats = {
        "items": len(items),
        "new_entries": created,
        "users_with_news": len(new_by_user),
        "notified": notified,
        "scanned": {"tenders": len(tenders), "signals": len(signals),
                    "edges": len(edges)},
    }
    if created:
        logger.info(
            "watchlist sweep: items={} new={} users={} notified={}",
            len(items), created, len(new_by_user), notified)
    return stats


async def sweep_watchlists() -> dict[str, Any]:
    """Fail-safe wrapper — η sweep ΠΟΤΕ δεν ρίχνει τον scheduler."""
    try:
        return await _sweep()
    except Exception as exc:  # noqa: BLE001
        logger.warning("watchlist sweep failed: {}", exc)
        return {"error": str(exc)}
