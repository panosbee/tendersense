"""Priority alerts — επείγουσες ειδοποιήσεις για high-value ευκαιρίες.

Διαφορετική λογική από το κανονικό digest sweep:

- Στέλνει αμέσως (παρακάμπτει quiet hours αν critical).
- Ενεργοποιείται όταν:
    1. Νέος διαγωνισμός με match score ≥ 0.75 ΚΑΙ deadline ≤ 7 ημέρες, ή
    2. Tender Analyzer report με participation_score ≥ 0.7, ή
    3. Pricing intelligence: η συνιστώμενη συνολική προσφορά είναι ≥ 50%
       κάτω από τον επίσημο προϋπολογισμό (δηλ. μεγάλη πιθανότητα να
       κερδίσει με υγιή προσφορά).
- Κάθε priority alert καταγράφεται στο ``priority_alerts`` collection με
  unique key (user_id, tender_id, kind) ώστε να μη ξανα-σταλεί.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger
from pymongo import ASCENDING

from backend.config import get_settings
from backend.core.notifications.service import _send_email, _send_telegram
from backend.db.mongo import get_db


PRIORITY_COLLECTION = "priority_alerts"


# ── Schema ────────────────────────────────────────────────────────────────
async def ensure_priority_indexes() -> None:
    db = get_db()
    coll = db[PRIORITY_COLLECTION]
    await coll.create_index(
        [("user_id", ASCENDING), ("tender_id", ASCENDING), ("kind", ASCENDING)],
        unique=True,
        name="uniq_priority",
    )
    await coll.create_index([("created_at", ASCENDING)], name="created_at_asc")


# ── Detection ─────────────────────────────────────────────────────────────
async def _candidates_deadline_imminent(
    user_id: ObjectId, *, min_score: float, days: int,
    floor_value_min: float | None = None,
) -> list[dict[str, Any]]:
    """Matches του user με υψηλό score και deadline κοντά."""
    db = get_db()
    horizon = datetime.now(timezone.utc) + timedelta(days=days)
    tender_match: dict[str, Any] = {
        "tender.status": "active",
        "tender.deadline": {"$exists": True, "$ne": None, "$lte": horizon, "$gte": datetime.now(timezone.utc)},
        "tender.duplicate_of": {"$exists": False},
    }
    pipeline: list[dict[str, Any]] = [
        {"$match": {
            "user_id": user_id,
            "score": {"$gte": min_score},
        }},
        {"$lookup": {
            "from": "tenders",
            "localField": "tender_id",
            "foreignField": "_id",
            "as": "tender",
        }},
        {"$unwind": "$tender"},
        {"$match": tender_match},
    ]
    if floor_value_min:
        # Enterprise floor: κόβει μόνο ΓΝΩΣΤΑ μικρά· τα άγνωστα μένουν.
        pipeline.append({"$match": {"$or": [
            {"tender.estimated_value_eur": {"$gte": float(floor_value_min)}},
            {"tender.estimated_value_eur": None},
            {"tender.estimated_value_eur": {"$exists": False}},
        ]}})
    pipeline += [
        {"$project": {
            "tender_id": 1, "score": 1, "product_name": 1, "product_sku": 1,
            "tender": 1,
        }},
        {"$limit": 25},
    ]
    return [d async for d in db.matches.aggregate(pipeline)]


async def _candidates_high_analyzer_score(
    user_id: ObjectId, *, min_score: float
) -> list[dict[str, Any]]:
    """Tenders όπου ο analyzer (global ή per-user) επέστρεψε υψηλή
    participation_score, ΚΑΙ ο user έχει τουλάχιστον ένα catalog match."""
    db = get_db()
    pipeline: list[dict[str, Any]] = [
        {"$match": {
            "kind": "tender_analyzer",
            "status": "completed",
            "payload.participation_score": {"$gte": min_score},
        }},
        {"$lookup": {
            "from": "matches",
            "let": {"tid": "$tender_id"},
            "pipeline": [
                {"$match": {
                    "$expr": {"$and": [
                        {"$eq": ["$tender_id", "$$tid"]},
                        {"$eq": ["$user_id", user_id]},
                    ]},
                }},
                {"$limit": 1},
            ],
            "as": "user_match",
        }},
        {"$match": {"user_match.0": {"$exists": True}}},
        {"$lookup": {
            "from": "tenders",
            "localField": "tender_id",
            "foreignField": "_id",
            "as": "tender",
        }},
        {"$unwind": "$tender"},
        {"$match": {
            "tender.status": "active",
            "tender.duplicate_of": {"$exists": False},
        }},
        {"$project": {
            "tender_id": 1,
            "tender": 1,
            "participation_score": "$payload.participation_score",
            "rationale": "$payload.participation_rationale",
        }},
        {"$limit": 25},
    ]
    return [d async for d in db.agent_reports.aggregate(pipeline)]


# ── Already-sent guard ────────────────────────────────────────────────────
async def _already_sent(
    user_id: ObjectId, tender_id: ObjectId, kind: str
) -> bool:
    db = get_db()
    doc = await db[PRIORITY_COLLECTION].find_one({
        "user_id": user_id,
        "tender_id": tender_id,
        "kind": kind,
    })
    return doc is not None


async def _record_sent(
    user_id: ObjectId, tender_id: ObjectId, kind: str, payload: dict[str, Any]
) -> None:
    db = get_db()
    await db[PRIORITY_COLLECTION].update_one(
        {"user_id": user_id, "tender_id": tender_id, "kind": kind},
        {"$set": {
            "user_id": user_id,
            "tender_id": tender_id,
            "kind": kind,
            "payload": payload,
            "created_at": datetime.now(timezone.utc),
        }},
        upsert=True,
    )


# ── Formatting ────────────────────────────────────────────────────────────
def _euro(v: Any) -> str:
    try:
        return f"€{float(v):,.0f}"
    except (TypeError, ValueError):
        return "—"


def _format_priority_telegram(alert: dict[str, Any], base_url: str) -> str:
    t = alert["tender"]
    kind = alert["kind"]
    icon = {"deadline_imminent": "⏰", "analyzer_high": "🎯", "pricing_opportunity": "💰"}.get(kind, "🚨")
    lines: list[str] = [
        f"{icon} *PRIORITY ALERT*",
        f"*{t.get('title', '—')[:160]}*",
        f"Φορέας: {t.get('authority_name', '—')}",
    ]
    if t.get("deadline"):
        lines.append(f"Λήξη: {t['deadline']}")
    if t.get("estimated_value_eur"):
        lines.append(f"Προϋπ.: {_euro(t['estimated_value_eur'])}")
    if alert.get("reason"):
        lines.append(f"\n_{alert['reason']}_")
    lines.append(f"\n{base_url}/tenders/{t['_id']}")
    return "\n".join(lines)


def _format_priority_email(alert: dict[str, Any], base_url: str) -> tuple[str, str, str]:
    t = alert["tender"]
    kind = alert["kind"]
    label = {
        "deadline_imminent": "Κοντινή λήξη με υψηλό match",
        "analyzer_high": "AI Analyzer: ευνοϊκή ευκαιρία",
        "pricing_opportunity": "Δυνατότητα ανταγωνιστικής τιμής",
    }.get(kind, "Priority alert")
    subject = f"[TenderSense] 🚨 {label} — {t.get('title', '')[:80]}"
    link = f"{base_url}/tenders/{t['_id']}"
    body_text = (
        f"PRIORITY ALERT — {label}\n\n"
        f"{t.get('title', '')}\n"
        f"Φορέας: {t.get('authority_name', '—')}\n"
        f"Λήξη: {t.get('deadline', '—')}\n"
        f"Προϋπολογισμός: {_euro(t.get('estimated_value_eur'))}\n\n"
        f"Λόγος: {alert.get('reason', '')}\n\n"
        f"{link}\n"
    )
    body_html = f"""<!doctype html>
<html><body style='font-family:system-ui,-apple-system,sans-serif;max-width:600px;margin:0 auto;padding:20px;'>
<h2 style='color:#dc2626;'>🚨 {label}</h2>
<h3>{t.get('title', '')}</h3>
<table cellpadding=4>
<tr><td><b>Φορέας:</b></td><td>{t.get('authority_name', '—')}</td></tr>
<tr><td><b>Λήξη:</b></td><td>{t.get('deadline', '—')}</td></tr>
<tr><td><b>Προϋπολογισμός:</b></td><td>{_euro(t.get('estimated_value_eur'))}</td></tr>
</table>
<p><i>{alert.get('reason', '')}</i></p>
<p><a href='{link}' style='display:inline-block;background:#4f46e5;color:#fff;padding:10px 18px;border-radius:6px;text-decoration:none;'>Άνοιγμα διαγωνισμού</a></p>
</body></html>"""
    return subject, body_html, body_text


# ── Delivery ──────────────────────────────────────────────────────────────
async def _deliver_alert(
    user_doc: dict[str, Any], alert: dict[str, Any], base_url: str
) -> dict[str, bool]:
    s = get_settings()
    prefs = user_doc.get("notification_prefs") or {}
    out = {"telegram": False, "email": False}

    bot_token = s.telegram_bot_token
    chat_id = prefs.get("telegram_chat_id")
    if prefs.get("telegram_enabled") and bot_token and chat_id:
        out["telegram"] = await _send_telegram(
            bot_token, chat_id, _format_priority_telegram(alert, base_url)
        )

    if prefs.get("email_enabled") and prefs.get("email_address"):
        subject, body_html, body_text = _format_priority_email(alert, base_url)
        out["email"] = await _send_email(
            prefs["email_address"], subject, body_html, body_text
        )

    return out


# ── Main sweep ────────────────────────────────────────────────────────────
async def sweep_priority_alerts() -> dict[str, Any]:
    """Σαρώνει όλους τους ενεργούς χρήστες για priority candidates."""
    s = get_settings()
    if not s.priority_alerts_enabled:
        return {"skipped": True, "reason": "disabled"}

    await ensure_priority_indexes()

    db = get_db()
    base_url = s.notifications_app_base_url.rstrip("/")

    users = []
    async for u in db.users.find({"active": True, "notification_prefs.enabled": True}):
        users.append(u)

    summary: dict[str, Any] = {
        "users": len(users),
        "alerts_sent": 0,
        "telegram_sent": 0,
        "email_sent": 0,
    }

    for user_doc in users:
        uid = user_doc["_id"]
        prefs = user_doc.get("notification_prefs") or {}
        if not prefs.get("priority_enabled", True):
            continue

        # 1. Imminent deadlines
        try:
            cands = await _candidates_deadline_imminent(
                uid,
                min_score=float(prefs.get("priority_min_match_score", 0.75)),
                days=int(prefs.get("priority_deadline_days", 7)),
                floor_value_min=user_doc.get("min_contract_value_eur"),
            )
        except Exception as e:
            logger.exception("priority deadline scan failed for {}: {}", uid, e)
            cands = []

        for c in cands:
            tid = c["tender_id"]
            if await _already_sent(uid, tid, "deadline_imminent"):
                continue
            alert = {
                "kind": "deadline_imminent",
                "tender": c["tender"],
                "reason": (
                    f"Match {int(c['score']*100)}% για {c.get('product_name', '—')} "
                    f"και λήξη σε λίγες ημέρες."
                ),
            }
            delivery = await _deliver_alert(user_doc, alert, base_url)
            if delivery["telegram"] or delivery["email"]:
                await _record_sent(uid, tid, "deadline_imminent", {
                    "score": c["score"], "delivery": delivery,
                })
                summary["alerts_sent"] += 1
                if delivery["telegram"]:
                    summary["telegram_sent"] += 1
                if delivery["email"]:
                    summary["email_sent"] += 1

        # 2. High analyzer participation_score
        try:
            cands2 = await _candidates_high_analyzer_score(
                uid,
                min_score=float(prefs.get("priority_min_analyzer_score", 0.7)),
            )
        except Exception as e:
            logger.exception("priority analyzer scan failed for {}: {}", uid, e)
            cands2 = []

        for c in cands2:
            tid = c["tender_id"]
            if await _already_sent(uid, tid, "analyzer_high"):
                continue
            alert = {
                "kind": "analyzer_high",
                "tender": c["tender"],
                "reason": (
                    f"AI Analyzer βαθμολόγησε καταλληλότητα "
                    f"{int(c['participation_score']*100)}%. "
                    f"{(c.get('rationale') or '')[:200]}"
                ),
            }
            delivery = await _deliver_alert(user_doc, alert, base_url)
            if delivery["telegram"] or delivery["email"]:
                await _record_sent(uid, tid, "analyzer_high", {
                    "score": c["participation_score"], "delivery": delivery,
                })
                summary["alerts_sent"] += 1
                if delivery["telegram"]:
                    summary["telegram_sent"] += 1
                if delivery["email"]:
                    summary["email_sent"] += 1

    if summary["alerts_sent"]:
        logger.info(
            "priority alerts: users={} sent={} (telegram={} email={})",
            summary["users"], summary["alerts_sent"],
            summary["telegram_sent"], summary["email_sent"],
        )
    return summary
