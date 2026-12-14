"""TenderSense notifications — Telegram + Email delivery for new matches.

Periodic sweep: for each active user, finds high-scoring unnotified matches
and pushes them via the channels enabled in `user.notification_prefs`.

All deliveries are best-effort. Failures are logged but do not block other
users / channels. Quiet hours (Europe/Athens) are respected.
"""
from __future__ import annotations

import asyncio
import math
import smtplib
import ssl
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from typing import Any

import httpx
from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.db.mongo import get_db
from backend.db.repositories import match_repo


# ── Quiet hours ────────────────────────────────────────────────────────

def _athens_hour() -> int:
    """Approximate Europe/Athens hour without zoneinfo dependency.

    Athens is UTC+2 (winter) / UTC+3 (summer DST). Last Sunday of March → Oct.
    """
    now = datetime.now(timezone.utc)
    y = now.year
    # Last Sunday of March
    d = datetime(y, 3, 31, tzinfo=timezone.utc)
    while d.weekday() != 6:
        d -= timedelta(days=1)
    dst_start = d.replace(hour=1)
    # Last Sunday of October
    d = datetime(y, 10, 31, tzinfo=timezone.utc)
    while d.weekday() != 6:
        d -= timedelta(days=1)
    dst_end = d.replace(hour=1)
    offset = 3 if dst_start <= now < dst_end else 2
    return (now.hour + offset) % 24


def _in_quiet_hours(start: int, end: int) -> bool:
    if start == end:
        return False
    h = _athens_hour()
    if start < end:
        return start <= h < end
    # Wraps midnight (e.g. 22 → 8)
    return h >= start or h < end


# ── Telegram ───────────────────────────────────────────────────────────

async def _send_telegram(bot_token: str, chat_id: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(url, json=payload)
            if r.status_code != 200:
                logger.warning(
                    "telegram delivery failed [{}] chat_id={}: {}",
                    r.status_code, chat_id, r.text[:200],
                )
                return False
            return True
    except Exception as e:
        logger.warning("telegram error: {}", e)
        return False


# ── Microsoft Teams (incoming webhook) ──────────────────────────────────

async def _send_teams(webhook_url: str, title: str, text: str) -> bool:
    """Στέλνει Adaptive Card στο Teams incoming webhook."""
    payload = {
        "type": "message",
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": {
                "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                "type": "AdaptiveCard",
                "version": "1.4",
                "body": [
                    {"type": "TextBlock", "size": "Medium", "weight": "Bolder",
                     "text": title, "wrap": True},
                    {"type": "TextBlock", "text": text, "wrap": True},
                ],
            },
        }],
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(webhook_url, json=payload)
            if r.status_code not in (200, 202):
                logger.warning("teams delivery failed [{}]: {}", r.status_code, r.text[:200])
                return False
            return True
    except Exception as e:
        logger.warning("teams error: {}", e)
        return False


def _format_match_teams_digest(matches: list[dict[str, Any]], base_url: str) -> str:
    """Μία γραμμή ανά match — score, τίτλος, αξία, λήξη."""
    lines = []
    for m in matches:
        title = (m.get("tender_title") or "—")[:70]
        score = round(float(m.get("score") or 0) * 100)
        value = m.get("tender_estimated_value_eur")
        deadline = m.get("tender_deadline") or m.get("deadline")
        dl = ""
        if deadline:
            try:
                dl = f" · λήξη {deadline.strftime('%d/%m')}"
            except AttributeError:
                dl = ""
        val = f" · €{value:,.0f}" if value else ""
        lines.append(f"- **{score}%** — {title}{val}{dl}")
    return "\n".join(lines[:10])


# ── Email (SMTP, blocking → thread pool) ────────────────────────────────

def _send_email_sync(
    *,
    host: str,
    port: int,
    username: str | None,
    password: str | None,
    use_tls: bool,
    from_addr: str,
    from_name: str,
    to_addr: str,
    subject: str,
    body_html: str,
    body_text: str,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{from_name} <{from_addr}>"
    msg["To"] = to_addr
    msg.set_content(body_text)
    msg.add_alternative(body_html, subtype="html")
    ctx = ssl.create_default_context()
    # Port 465 = implicit SSL (SMTP_SSL). Port 587 = STARTTLS. (cPanel default: 465)
    if port == 465 or not use_tls:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=20) as srv:
            if username and password:
                srv.login(username, password)
            srv.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as srv:
            srv.starttls(context=ctx)
            if username and password:
                srv.login(username, password)
            srv.send_message(msg)


async def _send_email(to_addr: str, subject: str, body_html: str, body_text: str) -> bool:
    s = get_settings()
    if not (s.smtp_host and s.smtp_from_email):
        logger.debug("email skipped: SMTP not configured")
        return False
    try:
        await asyncio.to_thread(
            _send_email_sync,
            host=s.smtp_host,
            port=s.smtp_port,
            username=s.smtp_username,
            password=s.smtp_password,
            use_tls=s.smtp_use_tls,
            from_addr=s.smtp_from_email,
            from_name=s.smtp_from_name,
            to_addr=to_addr,
            subject=subject,
            body_html=body_html,
            body_text=body_text,
        )
        return True
    except Exception as e:
        logger.warning("email delivery failed to {}: {}", to_addr, e)
        return False


# ── Formatting ─────────────────────────────────────────────────────────

def _euro(v: Any) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):,.2f} €"
    except (TypeError, ValueError):
        return "—"


def _format_match_telegram(m: dict[str, Any], base_url: str) -> str:
    score = m.get("score") or 0.0
    title = (m.get("tender_title") or "—").strip()
    authority = m.get("tender_authority_name") or "—"
    product = m.get("product_name") or m.get("product_sku") or "—"
    deadline = m.get("tender_deadline")
    deadline_s = deadline.strftime("%d/%m %H:%M") if deadline else "—"
    value = _euro(m.get("tender_estimated_value_eur"))
    url = m.get("tender_url") or f"{base_url}/matches"
    match_id = str(m.get("_id"))
    draft_url = f"{base_url}/matches#match-{match_id}"
    return (
        f"🎯 <b>Νέο match {score:.0%}</b>\n"
        f"📋 <b>{_html_escape(title)}</b>\n"
        f"🏥 {_html_escape(authority)}\n"
        f"📦 {_html_escape(product)}\n"
        f"💰 {value} | ⏰ Λήξη: {deadline_s}\n"
        f'🔗 <a href="{_html_escape(url)}">Διαγωνισμός</a> · '
        f'<a href="{_html_escape(draft_url)}">Inbox</a>'
    )


def _html_escape(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _format_email(matches: list[dict[str, Any]], base_url: str, company_name: str) -> tuple[str, str, str]:
    n = len(matches)
    subject = f"[TenderSense] {n} νέ{'ο' if n == 1 else 'α'} match{'' if n == 1 else 'es'} στο inbox σου"
    rows_html = []
    rows_text = []
    for m in matches:
        score = (m.get("score") or 0.0)
        title = m.get("tender_title") or "—"
        authority = m.get("tender_authority_name") or "—"
        product = m.get("product_name") or m.get("product_sku") or "—"
        deadline = m.get("tender_deadline")
        deadline_s = deadline.strftime("%d/%m/%Y %H:%M") if deadline else "—"
        value = _euro(m.get("tender_estimated_value_eur"))
        url = m.get("tender_url") or f"{base_url}/matches"
        rows_html.append(
            f"<tr>"
            f"<td style='padding:8px;border-bottom:1px solid #e5e7eb'><strong>{score:.0%}</strong></td>"
            f"<td style='padding:8px;border-bottom:1px solid #e5e7eb'>"
            f"<a href='{_html_escape(url)}' style='color:#4f46e5'>{_html_escape(title)}</a><br>"
            f"<span style='color:#64748b;font-size:12px'>{_html_escape(authority)}</span></td>"
            f"<td style='padding:8px;border-bottom:1px solid #e5e7eb'>{_html_escape(product)}</td>"
            f"<td style='padding:8px;border-bottom:1px solid #e5e7eb;white-space:nowrap'>{value}</td>"
            f"<td style='padding:8px;border-bottom:1px solid #e5e7eb;white-space:nowrap'>{deadline_s}</td>"
            f"</tr>"
        )
        rows_text.append(
            f"- [{score:.0%}] {title} ({authority}) | {product} | {value} | λήξη {deadline_s}\n  {url}"
        )
    body_html = (
        f"<div style='font-family:-apple-system,Segoe UI,sans-serif;max-width:720px;margin:auto'>"
        f"<h2 style='color:#1e293b'>{n} νέ{'ο' if n == 1 else 'α'} match{'' if n == 1 else 'es'} για {_html_escape(company_name)}</h2>"
        f"<table style='width:100%;border-collapse:collapse;font-size:14px'>"
        f"<thead><tr style='background:#f1f5f9;text-align:left'>"
        f"<th style='padding:8px'>Score</th><th style='padding:8px'>Διαγωνισμός</th>"
        f"<th style='padding:8px'>Προϊόν</th><th style='padding:8px'>Αξία</th>"
        f"<th style='padding:8px'>Λήξη</th></tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody></table>"
        f"<p style='margin-top:24px'><a href='{_html_escape(base_url)}/matches' "
        f"style='background:#4f46e5;color:white;padding:10px 18px;border-radius:6px;text-decoration:none'>Άνοιξε το Inbox →</a></p>"
        f"<p style='color:#94a3b8;font-size:12px;margin-top:32px'>"
        f"Λαμβάνεις αυτό το email επειδή το TenderSense βρήκε νέους διαγωνισμούς που ταιριάζουν στον κατάλογό σου. "
        f"Μπορείς να αλλάξεις τις προτιμήσεις από <a href='{_html_escape(base_url)}/settings'>τις ρυθμίσεις</a>."
        f"</p></div>"
    )
    body_text = (
        f"{n} νέα matches για {company_name}\n\n"
        + "\n\n".join(rows_text)
        + f"\n\nInbox: {base_url}/matches"
    )
    return subject, body_html, body_text


# ── Sweep ──────────────────────────────────────────────────────────────

async def notify_user(user_doc: dict[str, Any]) -> dict[str, Any]:
    """Push pending notifications for a single user. Returns delivery stats."""
    s = get_settings()
    prefs = user_doc.get("notification_prefs") or {}
    stats = {
        "user_id": str(user_doc["_id"]),
        "email": user_doc.get("email"),
        "checked": True,
        "matches": 0,
        "telegram_sent": 0,
        "email_sent": 0,
        "teams_sent": 0,
        "skipped_reason": None,
    }

    if not prefs.get("enabled", True):
        stats["skipped_reason"] = "prefs_disabled"
        return stats

    if _in_quiet_hours(int(prefs.get("quiet_hours_start", 22)), int(prefs.get("quiet_hours_end", 8))):
        stats["skipped_reason"] = "quiet_hours"
        return stats

    matches = await match_repo.find_unnotified(
        user_doc["_id"],
        min_score=float(prefs.get("min_score", 0.65)),
        limit=int(prefs.get("max_per_run", 10)),
        floor_value_min=user_doc.get("min_contract_value_eur"),
    )
    if not matches:
        stats["skipped_reason"] = "no_new"
        return stats

    stats["matches"] = len(matches)
    base_url = s.notifications_app_base_url.rstrip("/")
    delivered = False

    # Telegram
    bot_token = s.telegram_bot_token
    chat_id = prefs.get("telegram_chat_id")
    telegram_ok_ids: set[ObjectId] = set()
    if prefs.get("telegram_enabled") and bot_token and chat_id:
        ok = 0
        for m in matches:
            text = _format_match_telegram(m, base_url)
            if await _send_telegram(bot_token, chat_id, text):
                ok += 1
                telegram_ok_ids.add(m["_id"])
            await asyncio.sleep(0.4)  # Telegram rate-limit polite
        stats["telegram_sent"] = ok
        delivered = delivered or ok > 0

    # Email — single digest
    email_delivered = False
    if prefs.get("email_enabled") and prefs.get("email_address"):
        subject, body_html, body_text = _format_email(
            matches, base_url, user_doc.get("company_name") or "—"
        )
        if await _send_email(prefs["email_address"], subject, body_html, body_text):
            stats["email_sent"] = len(matches)
            delivered = True
            email_delivered = True

    # Microsoft Teams — incoming webhook digest
    stats["teams_sent"] = 0
    if prefs.get("teams_enabled") and s.teams_webhook_url:
        text = _format_match_teams_digest(matches, base_url)
        title = f"🎯 TenderSense — {len(matches)} νέα matches"
        if await _send_teams(s.teams_webhook_url, title, text):
            stats["teams_sent"] = len(matches)
            delivered = True

    # Σημείωσε notified ΜΟΝΟ όσα ΠΡΑΓΜΑΤΙΚΑ παραδόθηκαν σε κάποιο κανάλι —
    # αλλιώς partial Telegram delivery (π.χ. 3/10 OK) σημάδευε και τα 10
    # και τα 7 χαμένα δεν ξαναειδοποιούνταν ποτέ.
    notified_ids: set[ObjectId] = set()
    if email_delivered or stats["teams_sent"]:
        notified_ids.update(m["_id"] for m in matches)
    else:
        notified_ids.update(telegram_ok_ids)
    if notified_ids:
        await match_repo.mark_notified(list(notified_ids))
    elif not delivered:
        stats["skipped_reason"] = "no_channel_succeeded"

    return stats


async def sweep_all_users() -> dict[str, Any]:
    """Iterate every active user and deliver their pending notifications."""
    db = get_db()
    cursor = db.users.find({"active": True, "notification_prefs.enabled": True})
    summaries: list[dict[str, Any]] = []
    async for u in cursor:
        try:
            summaries.append(await notify_user(u))
        except Exception as e:
            logger.exception("notify_user crashed for {}: {}", u.get("email"), e)
            summaries.append({
                "user_id": str(u["_id"]),
                "email": u.get("email"),
                "error": str(e),
            })
    total_tg = sum(s.get("telegram_sent", 0) for s in summaries)
    total_em = sum(s.get("email_sent", 0) for s in summaries)
    if summaries and (total_tg or total_em):
        logger.info(
            "notifications sweep: users={} telegram={} email={}",
            len(summaries), total_tg, total_em,
        )
    return {
        "users_checked": len(summaries),
        "telegram_sent": total_tg,
        "email_sent": total_em,
        "details": summaries,
    }


async def send_test_telegram(user_doc: dict[str, Any]) -> bool:
    """Send a one-off test message to validate user's Telegram setup."""
    s = get_settings()
    prefs = user_doc.get("notification_prefs") or {}
    chat_id = prefs.get("telegram_chat_id")
    if not (s.telegram_bot_token and chat_id):
        return False
    return await _send_telegram(
        s.telegram_bot_token,
        chat_id,
        "✅ <b>TenderSense</b> — δοκιμαστικό μήνυμα. Οι ειδοποιήσεις λειτουργούν!",
    )


async def send_test_email(user_doc: dict[str, Any]) -> bool:
    prefs = user_doc.get("notification_prefs") or {}
    addr = prefs.get("email_address")
    if not addr:
        return False
    return await _send_email(
        addr,
        "[TenderSense] Δοκιμαστικό email",
        "<p>Δοκιμαστικό email από το TenderSense. Οι ειδοποιήσεις λειτουργούν.</p>",
        "Δοκιμαστικό email από το TenderSense. Οι ειδοποιήσεις λειτουργούν.",
    )


# ── Deadline Engine: κλιμάκωση D-7 → D-3 → D-1 ─────────────────────────

def _hours_until(dt: datetime | None) -> float | None:
    if not dt:
        return None
    now = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (dt - now).total_seconds() / 3600.0


# Ζώνες ειδοποίησης — ΣΕ ΑΥΞΟΥΣΑ σειρά ορίζοντα: ο στόχος = η μικρότερη
# ζώνη που «χωράει» το hours_until (π.χ. 50h → D3, 100h → D7).
_DEADLINE_MILESTONES: tuple[tuple[str, int], ...] = (
    ("D1", 24), ("D3", 72), ("D7", 168),
)
# «D2» = legacy 48h reminders (docs χωρίς πεδίο milestone) — μπλοκάρει
# D7/D3 (το ίδιο επίπεδο ειπώθηκε), ΔΕΝ μπλοκάρει το D1 (πιο επείγον).
_MILESTONE_RANK = {"D7": 1, "D3": 2, "D2": 3, "D1": 4}


def _target_milestone(hours: float | None) -> str | None:
    """Ποια ζώνη αρμόζει — None = εκτός ορίζοντα (δεν ειδοποιούμε ακόμη)."""
    if hours is None:
        return None
    for milestone, horizon in _DEADLINE_MILESTONES:
        if hours <= horizon:
            return milestone
    return None


def _best_sent_rank(sent: list[str | None]) -> int:
    """Το πιο «επείγον» milestone που έχει ήδη σταλεί (0 = κανένα)."""
    return max((_MILESTONE_RANK.get(m or "D2", 0) for m in sent), default=0)


def _milestone_copy(milestone: str, hours: float | None) -> tuple[str, str]:
    """(lead_text «σε Χ ημέρες/αύριο», headline) — pure, τεσταριστό."""
    if milestone == "D1":
        if hours is not None and hours <= 12:
            return "σήμερα", "🚨 ΛΗΓΕΙ ΣΗΜΕΡΑ!"
        return "αύριο", "🚨 ΛΗΓΕΙ ΑΥΡΙΟ!"
    if milestone == "D3":
        days = max(2, math.ceil(hours / 24)) if hours is not None else 3
        return f"σε {days} ημέρες", "⏰ Πλησιάζει η λήξη — απόφαση τώρα"
    days = max(4, math.ceil(hours / 24)) if hours is not None else 7
    return f"σε {days} ημέρες", "⏳ Λήγει — καιρός να αποφασίσεις"


async def sweep_deadline_reminders() -> dict[str, Any]:
    """Deadline Engine — κλιμακωμένες υπενθυμίσεις D-7 / D-3 / D-1.

    Ένα reminder ΑΝΑ ζώνη ανά (user, match) — ΠΟΤΕ το ίδιο επίπεδο δύο φορές,
    ΠΟΤΕ πίσω σε ηπιότερο (κρατά το max rank στο deadline_reminders).
    Quiet hours respected. Μόνο επιτυχημένες αποστολές καταγράφονται.
    """
    s = get_settings()
    db = get_db()
    horizon_hours = float(s.deadline_reminder_hours)
    now = datetime.now(timezone.utc)
    until = now + timedelta(hours=horizon_hours)

    cursor = db.matches.find(
        {
            "user_status": "interested",
            "tender_deadline": {"$gte": now, "$lt": until},
        },
    )
    sent_tg = 0
    sent_em = 0
    checked = 0
    per_milestone: dict[str, int] = {}
    async for m in cursor:
        checked += 1
        hours = _hours_until(m.get("tender_deadline"))
        target = _target_milestone(hours)
        if target is None:
            continue
        user_id = m.get("user_id")
        match_id = m["_id"]

        sent_docs = await db.deadline_reminders.find(
            {"user_id": user_id, "match_id": match_id}, {"milestone": 1},
        ).to_list(length=10)
        if _best_sent_rank([d.get("milestone") for d in sent_docs]) >= _MILESTONE_RANK[target]:
            continue

        user = await db.users.find_one({"_id": user_id})
        if not user or not user.get("active", True):
            continue
        prefs = user.get("notification_prefs") or {}
        if not prefs.get("enabled", True):
            continue
        if _in_quiet_hours(
            int(prefs.get("quiet_hours_start", 22)),
            int(prefs.get("quiet_hours_end", 8)),
        ):
            continue

        lead, headline = _milestone_copy(target, hours)
        title = (m.get("tender_title") or "—").strip()
        authority = m.get("tender_authority_name") or "—"
        product = m.get("product_name") or m.get("product_sku") or "—"
        score = m.get("score") or 0.0
        base_url = s.notifications_app_base_url.rstrip("/")
        delivered = False

        draft_line_tg = ""
        draft_line_mail = ""
        if target == "D1":
            draft = await db.drafts.find_one({"match_id": match_id}, {"_id": 1})
            if draft:
                draft_line_tg = (
                    f'📄 <a href="{_html_escape(base_url)}/drafts">'
                    f"Το προσχέδιό σου είναι έτοιμο</a>\n")
                draft_line_mail = (
                    f"<p><a href='{_html_escape(base_url)}/drafts'>"
                    f"Το προσχέδιό σου είναι έτοιμο →</a></p>")
            else:
                prop_url = f"{base_url}/proposal/{m.get('tender_id') or ''}"
                draft_line_tg = (
                    f'✍️ <a href="{_html_escape(prop_url)}">'
                    f"Ξεκίνα το προσχέδιο</a>\n")
                draft_line_mail = (
                    f"<p><a href='{_html_escape(prop_url)}'>"
                    f"Ξεκίνα το προσχέδιο →</a></p>")

        bot_token = s.telegram_bot_token
        chat_id = prefs.get("telegram_chat_id")
        if prefs.get("telegram_enabled") and bot_token and chat_id:
            text = (
                f"{headline}\n"
                f"📋 <b>{_html_escape(title)}</b>\n"
                f"🏥 {_html_escape(authority)}\n"
                f"📦 {_html_escape(product)} | Score {score:.0%}\n"
                f"⏱ Λήγει {lead}\n"
                + draft_line_tg
                + f'🔗 <a href="{_html_escape(base_url)}/matches">Inbox</a>'
            )
            if await _send_telegram(bot_token, chat_id, text):
                sent_tg += 1
                delivered = True
            await asyncio.sleep(0.4)

        if prefs.get("email_enabled") and prefs.get("email_address"):
            subject = f"[TenderSense] {headline} — {title[:80]}"
            body = (
                f"<p>{headline} Ο διαγωνισμός "
                f"<strong>{_html_escape(title)}</strong> "
                f"({_html_escape(authority)}) για το προϊόν "
                f"<strong>{_html_escape(product)}</strong> λήγει {lead}.</p>"
                + draft_line_mail
                + f"<p><a href='{_html_escape(base_url)}/matches' "
                f"style='background:#4f46e5;color:white;padding:10px 18px;"
                f"border-radius:6px;text-decoration:none'>Άνοιξε το Inbox →</a></p>"
            )
            if await _send_email(prefs["email_address"], subject, body, body):
                sent_em += 1
                delivered = True

        if delivered:
            await db.deadline_reminders.update_one(
                {"user_id": user_id, "match_id": match_id, "milestone": target},
                {"$set": {
                    "user_id": user_id,
                    "match_id": match_id,
                    "milestone": target,
                    "hours_before": round(hours or 0.0, 1),
                    "created_at": now,
                }},
                upsert=True,
            )
            per_milestone[target] = per_milestone.get(target, 0) + 1

    if checked:
        logger.info(
            "deadline reminders: checked={} telegram={} email={} milestones={}",
            checked, sent_tg, sent_em, per_milestone,
        )
    return {
        "checked": checked,
        "telegram_sent": sent_tg,
        "email_sent": sent_em,
        "milestones": per_milestone,
    }
