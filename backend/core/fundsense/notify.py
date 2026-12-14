"""FundSense — ειδοποιήσεις προθεσμιών (deadline sweeps).

Επιλέγει **μόνο σχετικές** προσκλήσεις (≥2 keyword hits από τα τμήματα του
ιδρύματος ή χειροκίνητα keywords στις προτιμήσεις) που λήγουν σε 14/7/3
ημέρες και στέλνει digest από τα **ίδια κανάλια** του TenderSense
(email/Telegram/Teams). Μία ειδοποίηση ανά (user, source_id, bucket) — ποτέ
spam. Χωρίς keywords δεν στέλνεται τίποτα (καμία μαντεψιά).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

LOG = "fs_notify_log"
BUCKETS = (14, 7, 3)
_WINDOW_DAYS = 15
_MAX_ITEMS = 5


def bucket_for(days_left: int) -> int | None:
    """Το πιο «σφιχτό» bucket που καλύπτει τη μέρα — 3/7/14 (από τα μέσα)."""
    for bucket in sorted(BUCKETS):
        if days_left <= bucket:
            return bucket
    return None


def select_matches(
    opportunities: list[dict[str, Any]], keywords: list[str],
    *, now: datetime, limit: int = _MAX_ITEMS, min_hits: int = 2,
) -> list[dict[str, Any]]:
    """Καθαρή συνάρτηση: σχετικές προσκλήσεις που λήγουν σύντομα (testable)."""
    from backend.core.fundsense.institutions import _fold, _keyword_hit

    folded = sorted({_fold(k) for k in keywords if _fold(k)})
    if not folded:
        return []
    out: list[dict[str, Any]] = []
    for opp in opportunities:
        deadline = opp.get("deadline")
        if not isinstance(deadline, datetime):
            continue
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        days_left = (deadline - now).days
        if days_left < 0:
            continue
        bucket = bucket_for(days_left)
        if bucket is None:
            continue
        raw = opp.get("raw") or {}
        from backend.core.fundsense.documents import clean_text

        hay = _fold(" ".join(str(x) for x in (
            opp.get("title"), opp.get("summary"), opp.get("program"),
            opp.get("topic"),
            clean_text(raw.get("specificObjective")),
            clean_text(raw.get("destinationDescription")),
            clean_text(raw.get("topicConditions")),
            " ".join(raw.get("keywords") or [])) if x))
        hay_ns = hay.replace(" ", "")
        hits = sum(1 for kw in folded if _keyword_hit(kw, hay, hay_ns))
        if hits < min_hits:
            continue
        out.append({
            "source_id": opp.get("source_id"),
            "title": opp.get("title"),
            "url": opp.get("source_url"),
            "program": opp.get("program"),
            "days_left": days_left,
            "bucket": bucket,
            "deadline": deadline.date().isoformat(),
            "hits": hits,
        })
    out.sort(key=lambda x: (x["days_left"], -x["hits"]))
    return out[:limit]


async def _keywords_for_user(db: Any, user_doc: dict[str, Any]) -> list[str]:
    prefs = user_doc.get("notification_prefs") or {}
    manual = [str(k).strip() for k in (prefs.get("fs_keywords") or [])
              if str(k).strip()]
    if manual:
        return manual
    if user_doc.get("segment") == "institution":
        from backend.core.fundsense.institutions import (
            _all_keywords, get_institution)

        inst = await get_institution(db, user_doc["_id"])
        if inst:
            return _all_keywords(inst)
    return []


def _digest(matches: list[dict[str, Any]], base_url: str) -> tuple[str, str, str]:
    from backend.core.notifications.service import _html_escape

    subject = f"FundSense — {len(matches)} προσκλήσεις λήγουν σύντομα"
    text_lines = ["FundSense — προθεσμίες χρηματοδότησης", ""]
    html_rows = []
    for m in matches:
        days = m["days_left"]
        line = (f"- [{days} ημέρες] {m['title']} "
                f"({m.get('program') or '—'}) · λήξη {m['deadline']}")
        if m.get("url"):
            line += f" · {m['url']}"
        text_lines.append(line)
        html_rows.append(
            f"<li><b>{days} ημέρες</b> — {_html_escape(str(m['title']))}"
            f" ({_html_escape(str(m.get('program') or '—'))}, λήξη "
            f"{m['deadline']})"
            + (f' — <a href="{_html_escape(str(m["url"]))}">πηγή</a>'
               if m.get("url") else "")
            + "</li>")
    text_lines.append("")
    text_lines.append(f"Άνοιξε το FundSense: {base_url}/fundsense")
    body_text = "\n".join(text_lines)
    body_html = (
        "<p>Προσκλήσεις χρηματοδότησης που λήγουν σύντομα, με βάση τα "
        "θέματα του προφίλ σας:</p><ul>" + "".join(html_rows) + "</ul>"
        f'<p><a href="{base_url}/fundsense">Άνοιξε το FundSense →</a></p>'
    )
    return subject, body_html, body_text


async def sweep(db: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """Ένας κύκλος ειδοποιήσεων — επιστρέφει stats για το scheduler."""
    from backend.config import get_settings
    from backend.core.notifications.service import (
        _in_quiet_hours, _send_email, _send_teams, _send_telegram)

    now = now or datetime.now(timezone.utc)
    settings = get_settings()
    base_url = settings.notifications_app_base_url.rstrip("/")

    opportunities = [d async for d in db["fs_opportunities"].find(
        {"call_status": "open",
         "deadline": {"$gte": now,
                      "$lte": now + timedelta(days=_WINDOW_DAYS)}},
        {"source_id": 1, "title": 1, "summary": 1, "program": 1, "topic": 1,
         "source_url": 1, "deadline": 1}).limit(2000)]

    users = [u async for u in db.users.find(
        {"license_status": "active",
         "$or": [{"is_admin": True}, {"fundsense_beta": True},
                 {"segment": "institution"},
                 {"plan": {"$in": ["business", "enterprise"]}}]},
        {"email": 1, "segment": 1, "company_name": 1,
         "notification_prefs": 1})]

    stats: dict[str, Any] = {
        "users_checked": len(users), "opportunities": len(opportunities),
        "notified": 0, "items": 0, "skipped_no_keywords": 0,
        "skipped_no_new": 0, "skipped_no_channel": 0}
    for user_doc in users:
        prefs = user_doc.get("notification_prefs") or {}
        if not prefs.get("enabled", True):
            continue
        if _in_quiet_hours(int(prefs.get("quiet_hours_start", 22)),
                           int(prefs.get("quiet_hours_end", 8))):
            continue
        keywords = await _keywords_for_user(db, user_doc)
        if not keywords:
            stats["skipped_no_keywords"] += 1
            continue
        matches = select_matches(opportunities, keywords, now=now)
        if not matches:
            stats["skipped_no_new"] += 1
            continue
        seen: set[str] = set()
        async for row in db[LOG].find(
                {"user_id": user_doc["_id"],
                 "created_at": {"$gte": now - timedelta(days=30)}},
                {"source_id": 1, "bucket": 1}):
            seen.add(f"{row.get('source_id')}:{row.get('bucket')}")
        pending = [m for m in matches
                   if f"{m['source_id']}:{m['bucket']}" not in seen]
        if not pending:
            stats["skipped_no_new"] += 1
            continue

        subject, body_html, body_text = _digest(pending, base_url)
        delivered = False
        bot_token = settings.telegram_bot_token
        chat_id = prefs.get("telegram_chat_id")
        if prefs.get("telegram_enabled") and bot_token and chat_id:
            if await _send_telegram(bot_token, chat_id, body_text[:3800]):
                delivered = True
        if prefs.get("email_enabled") and prefs.get("email_address"):
            if await _send_email(prefs["email_address"], subject, body_html,
                                 body_text):
                delivered = True
        if prefs.get("teams_enabled") and settings.teams_webhook_url:
            if await _send_teams(settings.teams_webhook_url, subject,
                                 body_text):
                delivered = True

        if not delivered:
            stats["skipped_no_channel"] += 1
            continue
        await db[LOG].insert_many([{
            "user_id": user_doc["_id"],
            "source_id": m["source_id"],
            "bucket": m["bucket"],
            "days_left": m["days_left"],
            "created_at": now,
        } for m in pending])
        stats["notified"] += 1
        stats["items"] += len(pending)
        logger.info("fundsense deadlines: user={} items={}",
                    user_doc.get("email"), len(pending))
    return stats
