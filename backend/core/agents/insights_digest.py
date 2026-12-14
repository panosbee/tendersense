"""Proactive daily insights digest (v2 — «Το δελτίο σου»).

Every morning (Europe/Athens), for each active user with notifications
enabled, this sweep collects what changed recently (new matches, wins,
losses, pricing intel) and asks DeepSeek V4-Pro for a short, actionable
digest. Delivered via the user's enabled channels, one digest per day.

v2: deterministic top-3 «Σημερινές Δράσεις» (deadlines D-7/D-3/D-1,
watchlist moves, new matches) rendered από τον κώδικα — ο LLM γράφει μόνο
το πλαίσιο/σχολιασμό, ποτέ δεν ξαναγράφει τη λίστα. Evidence-first: οι
δράσεις υπολογίζονται καθαρά (pure) και είναι testable.
"""
from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.core.notifications.service import (
    _html_escape,
    _hours_until,
    _send_email,
    _send_telegram,
)
from backend.db.mongo import get_db

COLLECTION = "insights_digests"

_SYSTEM_PROMPT = (
    "Είσαι ο TenderSense insights συντάκτης. Γράφεις ΣΥΝΤΟΜΑ στα ελληνικά για "
    "προμηθευτή δημοσίου. Κανόνες: ΜΟΝΟ δεδομένα που σου δίνονται παρακάτω — ποτέ "
    "μην εφεύρεις τιμές, ονόματα ή ημερομηνίες. Οι «ΣΗΜΕΡΙΝΕΣ ΔΡΑΣΕΙΣ» εμφανίζονται "
    "ΑΥΤΟΥΣΙΕΣ στον χρήστη — ΜΗΝ τις λιστάρεις ξανά. Γράψε 2-4 γραμμές πλαίσιο: "
    "τι σημαίνει το σκηνικό της ημέρας, τι να προσέξει, ένα actionable tip. "
    "Αν κάτι λείπει από τα δεδομένα, μην το αναφέρεις."
)


def _day_key(now: datetime) -> str:
    return now.strftime("%Y-%m-%d")


def _deadline_when(hours: float) -> str:
    """Ανθρώπινη απόσταση λήξης (pure)."""
    if hours <= 6:
        return "σε λίγες ώρες"
    if hours <= 24:
        return "σήμερα"
    return f"σε {math.ceil(hours / 24)} ημέρες"


def _build_actions(
    *,
    deadlines: list[dict[str, Any]],
    new_matches: list[dict[str, Any]],
    watch_unread: int,
    watch_titles: list[str],
) -> list[dict[str, Any]]:
    """Top-3 «Σημερινές Δράσεις» — καθαρά ντετερμινιστικό (pure).

    deadlines: [{tender_id, title, authority, hours_left, has_draft}] ήδη
    ταξινομημένα κατά αύξουσα λήξη. new_matches: κατά φθίνουσα score.
    """
    acts: list[dict[str, Any]] = []

    for d in deadlines:
        hours = float(d.get("hours_left") or 0)
        when = _deadline_when(hours)
        title = str(d.get("title") or "").strip() or "Διαγωνισμός"
        tid = str(d.get("tender_id") or "")
        if hours <= 24:
            if d.get("has_draft"):
                acts.append({
                    "kind": "deadline_d1", "icon": "🚨", "priority": 100,
                    "title": f"Λήγει {when} — ολοκλήρωσε & υπέβαλε",
                    "subtitle": title, "url": "/drafts",
                })
            else:
                acts.append({
                    "kind": "deadline_d1", "icon": "🚨", "priority": 98,
                    "title": f"Λήγει {when} — ξεκίνα το προσχέδιο",
                    "subtitle": title, "url": f"/proposal/{tid}",
                })
        elif hours <= 72:
            acts.append({
                "kind": "deadline_d3", "icon": "⏰", "priority": 85,
                "title": f"Λήγει {when} — πάρε απόφαση",
                "subtitle": title, "url": f"/tenders/{tid}",
            })
        elif hours <= 168:
            acts.append({
                "kind": "deadline_d7", "icon": "📅", "priority": 70,
                "title": f"Λήγει {when} — δες το",
                "subtitle": title, "url": f"/tenders/{tid}",
            })

    if watch_unread > 0:
        sub = " · ".join(t for t in watch_titles if t)[:200] or None
        acts.append({
            "kind": "watch", "icon": "👁", "priority": 65,
            "title": f"{watch_unread} νέ"
            + ("α" if watch_unread != 1 else "ο")
            + " στις κινήσεις των Ακολουθώ σου",
            "subtitle": sub, "url": "/watchlist",
        })

    if new_matches:
        top = new_matches[0]
        score = float(top.get("score") or 0)
        sub_parts = [str(top.get("tender_authority_name") or "").strip()]
        if score:
            sub_parts.append(f"match {score:.0%}")
        extra = len(new_matches) - 1
        if extra > 0:
            sub_parts.append(f"+{extra} ακόμη")
        acts.append({
            "kind": "new_match", "icon": "✨", "priority": 60,
            "title": f"Νέο match: {str(top.get('tender_title') or '')[:90]}",
            "subtitle": " · ".join(p for p in sub_parts if p) or None,
            "url": "/matches",
        })

    acts.sort(key=lambda a: -a["priority"])
    return acts[:3]


def _render_actions_tg(actions: list[dict[str, Any]], base_url: str) -> str:
    """Telegram HTML για τη λίστα δράσεων (pure)."""
    if not actions:
        return "🎯 <b>Σήμερα:</b> καθαρή μέρα — μηδέν εκκρεμότητες ✅"
    lines = ["🎯 <b>Σήμερα:</b>"]
    for i, a in enumerate(actions, 1):
        lines.append(f"{i}. {a.get('icon') or ''} <b>{_html_escape(str(a.get('title') or ''))}</b>".strip())
        if a.get("subtitle"):
            lines.append(f"   {_html_escape(str(a['subtitle']))}")
        lines.append(f'   → <a href="{_html_escape(base_url + str(a.get("url") or ""))}">Άνοιξε</a>')
    return "\n".join(lines)


def _render_actions_text(actions: list[dict[str, Any]], base_url: str) -> str:
    """Plain text (email fallback κ.λπ.) για τη λίστα δράσεων (pure)."""
    if not actions:
        return "🎯 Σήμερα: καθαρή μέρα — μηδέν εκκρεμότητες ✅"
    lines = ["🎯 Σήμερα:"]
    for i, a in enumerate(actions, 1):
        lines.append(f"{i}. {a.get('title') or ''}")
        if a.get("subtitle"):
            lines.append(f"   {a['subtitle']}")
        lines.append(f"   → {base_url}{a.get('url') or ''}")
    return "\n".join(lines)


def _render_actions_email_html(actions: list[dict[str, Any]], base_url: str) -> str:
    """HTML (email) για τη λίστα δράσεων (pure)."""
    if not actions:
        return (
            "<p style='background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;"
            "padding:12px 16px'>🎯 <b>Σήμερα:</b> καθαρή μέρα — μηδέν εκκρεμότητες ✅</p>"
        )
    items = []
    for a in actions:
        sub = (
            f"<br><small style='color:#6b7280'>{_html_escape(str(a['subtitle']))}</small>"
            if a.get("subtitle") else ""
        )
        items.append(
            f"<li style='margin-bottom:8px'><b>{_html_escape(str(a.get('title') or ''))}</b>{sub}"
            f"<br><a href='{_html_escape(base_url + str(a.get('url') or ''))}'>Άνοιξε →</a></li>"
        )
    return (
        "<div style='background:#eef2ff;border:1px solid #c7d2fe;border-radius:8px;"
        "padding:12px 16px'><b>🎯 Σήμερα:</b><ol style='margin:8px 0 0 18px;padding:0'>"
        + "".join(items) + "</ol></div>"
    )


async def _user_facts(user_id: Any, now: datetime) -> dict[str, Any]:
    db = get_db()
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)

    new_matches = await db.matches.find(
        {
            "user_id": user_id,
            "product_deleted_at": None,
            "matched_at": {"$gte": week_ago},
        },
        {
            "tender_title": 1,
            "tender_authority_name": 1,
            "tender_deadline": 1,
            "tender_estimated_value_eur": 1,
            "score": 1,
        },
    ).sort("score", -1).limit(5).to_list(5)

    outcomes = await db.matches.find(
        {
            "user_id": user_id,
            "product_deleted_at": None,
            "user_status": {"$in": ["won", "lost"]},
            "user_feedback_at": {"$gte": month_ago},
        },
        {
            "tender_title": 1,
            "tender_authority_name": 1,
            "tender_estimated_value_eur": 1,
            "user_status": 1,
        },
    ).sort("user_feedback_at", -1).limit(5).to_list(5)

    pricing_reports = await db.agent_reports.find(
        {
            "user_id": {"$in": [user_id, None]},
            "kind": "price_intelligence",
            "status": "completed",
        },
        {"payload.suggested_bid_eur": 1, "payload.price_strategy": 1, "updated_at": 1},
    ).sort("updated_at", -1).limit(2).to_list(2)

    interested = await db.matches.find(
        {
            "user_id": user_id,
            "product_deleted_at": None,
            "user_status": "interested",
            "tender_deadline": {"$gte": now, "$lte": now + timedelta(hours=168)},
        },
        {
            "tender_id": 1,
            "tender_title": 1,
            "tender_deadline": 1,
        },
    ).sort("tender_deadline", 1).limit(10).to_list(10)

    deadlines: list[dict[str, Any]] = []
    if interested:
        mids = [m["_id"] for m in interested]
        with_draft = await db.drafts.find(
            {"match_id": {"$in": mids}}, {"match_id": 1}
        ).to_list(length=50)
        draft_set = {d.get("match_id") for d in with_draft}
        for m in interested:
            hours = _hours_until(m.get("tender_deadline"))
            if hours is None or hours <= 0:
                continue
            deadlines.append({
                "tender_id": str(m.get("tender_id") or ""),
                "title": m.get("tender_title") or "",
                "hours_left": hours,
                "has_draft": m["_id"] in draft_set,
            })

    watch_unread = await db.watchlist_feed.count_documents(
        {"user_id": user_id, "read": False}
    )
    watch_titles: list[str] = []
    if watch_unread:
        rows = await db.watchlist_feed.find(
            {"user_id": user_id, "read": False}, {"title": 1}
        ).sort("created_at", -1).limit(3).to_list(3)
        watch_titles = [str(r.get("title") or "") for r in rows if r.get("title")]

    return {
        "new_matches": new_matches,
        "outcomes": outcomes,
        "pricing_reports": pricing_reports,
        "deadlines": deadlines,
        "watch_unread": watch_unread,
        "watch_titles": watch_titles,
    }


def _facts_block(facts: dict[str, Any], actions: list[dict[str, Any]] | None = None) -> str:
    lines: list[str] = []
    lines.append("=== ΣΗΜΕΡΙΝΕΣ ΔΡΑΣΕΙΣ (ΕΤΟΙΜΕΣ — ΜΗΝ τις ξαναγράψεις) ===")
    if actions:
        for i, a in enumerate(actions, 1):
            sub = f" — {a.get('subtitle')}" if a.get("subtitle") else ""
            lines.append(f"{i}. {a.get('title')}{sub}")
    else:
        lines.append("- (καθαρή μέρα: μηδέν εκκρεμότητες)")
    lines.append("")
    lines.append("=== ΝΕΑ MATCHES (τελευταίες 7 ημέρες) ===")
    if facts["new_matches"]:
        for m in facts["new_matches"]:
            deadline = m.get("tender_deadline")
            deadline_s = deadline.strftime("%d/%m %H:%M") if deadline else "άγνωστη"
            lines.append(
                f"- [{float(m.get('score') or 0):.0%}] {m.get('tender_title')} "
                f"({m.get('tender_authority_name')}) — λήξη {deadline_s}"
            )
    else:
        lines.append("- (κανένα)")
    lines.append("")
    lines.append("=== ΝΙΚΕΣ / ΗΤΤΕΣ (τελευταίες 30 ημέρες) ===")
    if facts["outcomes"]:
        for o in facts["outcomes"]:
            status = "ΚΕΡΔΗΘΗΚΕ" if o.get("user_status") == "won" else "ΧΑΘΗΚΕ"
            lines.append(f"- {status}: {o.get('tender_title')} ({o.get('tender_authority_name')})")
    else:
        lines.append("- (κανένα καταγεγραμμένο αποτέλεσμα)")
    lines.append("")
    lines.append("=== ΠΡΟΣΦΑΤΟ PRICING INTELLIGENCE ===")
    if facts["pricing_reports"]:
        for p in facts["pricing_reports"]:
            payload = p.get("payload") or {}
            bid = payload.get("suggested_bid_eur")
            strategy = payload.get("price_strategy")
            lines.append(f"- προτεινόμενη προσφορά: {bid} €" if bid else "- (χωρίς προτεινόμενη τιμή)")
            if strategy:
                lines.append(f"  στρατηγική: {strategy}")
    else:
        lines.append("- (κανένα)")
    return "\n".join(lines)


async def _build_digest(
    facts: dict[str, Any], actions: list[dict[str, Any]] | None = None
) -> tuple[str, float]:
    s = get_settings()
    client = get_llm_client()
    prompt = (
        f"{_facts_block(facts, actions)}\n\n"
        "Γράψε το πλαίσιο της ημέρας για τον χρήστη βάσει ΜΟΝΟ των παραπάνω στοιχείων."
    )
    resp = await client.chat.completions.create(
        model=s.llm_model_chat,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        temperature=0.3,
        max_tokens=1200,
        extra_body=NO_THINKING,
    )
    usage = resp.usage
    in_tok = getattr(usage, "prompt_tokens", 0) or 0
    out_tok = getattr(usage, "completion_tokens", 0) or 0
    cost = estimate_cost_eur(s.llm_model_chat, in_tok, out_tok)
    return (resp.choices[0].message.content or "").strip(), cost


async def sweep_insights_digests() -> dict[str, Any]:
    """Build + deliver one daily insights digest per eligible user."""
    s = get_settings()
    db = get_db()
    now = datetime.now(UTC)
    day = _day_key(now)

    cursor = db.users.find(
        {
            "active": True,
            "license_status": "active",
            "notification_prefs.enabled": True,
        }
    )
    delivered = 0
    skipped = 0
    failures = 0
    with_actions = 0
    cost_eur = 0.0

    async for user in cursor:
        user_id = user["_id"]
        try:
            exists = await db[COLLECTION].find_one(
                {"user_id": user_id, "day": day}
            )
            if exists:
                skipped += 1
                continue

            facts = await _user_facts(user_id, now)
            actions = _build_actions(
                deadlines=facts["deadlines"],
                new_matches=facts["new_matches"],
                watch_unread=facts["watch_unread"],
                watch_titles=facts["watch_titles"],
            )
            if not actions and not facts["new_matches"] and not facts["outcomes"]:
                skipped += 1
                continue

            digest, cost = await _build_digest(facts, actions)
            cost_eur += cost
            if not digest:
                continue

            prefs = user.get("notification_prefs") or {}
            base_url = s.notifications_app_base_url.rstrip("/")
            sent = False

            bot_token = s.telegram_bot_token
            chat_id = prefs.get("telegram_chat_id")
            if prefs.get("telegram_enabled") and bot_token and chat_id:
                text = (
                    f"☀️ <b>Καλημέρα! Το δελτίο σου</b>\n\n"
                    f"{_render_actions_tg(actions, base_url)}\n\n"
                    f"📊 {digest}\n\n"
                    f'🔗 <a href="{_html_escape(base_url)}/matches">Inbox</a>'
                )
                if await _send_telegram(bot_token, chat_id, text):
                    sent = True

            if prefs.get("email_enabled") and prefs.get("email_address"):
                html_body = (
                    f"<div style='font-family:-apple-system,Segoe UI,sans-serif;max-width:720px'>"
                    f"<h2>☀️ Καλημέρα! Το δελτίο σου</h2>"
                    f"{_render_actions_email_html(actions, base_url)}"
                    f"<div style='white-space:pre-wrap;margin-top:16px'>{_html_escape(digest)}</div>"
                    f"<p style='margin-top:24px'><a href='{_html_escape(base_url)}/matches' "
                    f"style='background:#4f46e5;color:white;padding:10px 18px;border-radius:6px;"
                    f"text-decoration:none'>Άνοιξε το Inbox →</a></p></div>"
                )
                if await _send_email(
                    prefs["email_address"],
                    "☀️ TenderSense — το δελτίο σου",
                    html_body,
                    digest,
                ):
                    sent = True

            if sent:
                await db[COLLECTION].update_one(
                    {"user_id": user_id, "day": day},
                    {"$set": {
                        "user_id": user_id,
                        "day": day,
                        "digest": digest,
                        "actions": actions,
                        "watch_unread": facts["watch_unread"],
                        "cost_eur": cost,
                        "created_at": now,
                    }},
                    upsert=True,
                )
                delivered += 1
                if actions:
                    with_actions += 1
        except Exception as exc:  # noqa: BLE001
            failures += 1
            logger.exception(
                "insights digest failed for {}: {}", user.get("email"), exc
            )

    if delivered or failures:
        logger.info(
            "insights digests: delivered={} skipped={} failures={} cost=€{:.4f}",
            delivered, skipped, failures, cost_eur,
        )
    return {
        "delivered": delivered,
        "skipped": skipped,
        "failures": failures,
        "with_actions": with_actions,
        "cost_eur": round(cost_eur, 4),
    }
