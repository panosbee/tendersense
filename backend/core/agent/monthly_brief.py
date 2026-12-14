"""Μηνιαία προσωποποιημένη ενημέρωση (monthly brief).

Κάθε 1η του μήνα (07:30): μια σύνοψη «τι έγινε τον μήνα σου και τι έρχεται»
για κάθε ενεργό χρήστη — ως event του Πράκτορα (φαίνεται στο 🔔 και στο
PDF report). Όλα τα νούμερα με n. Αν δεν υπάρχει τίποτα: σιωπή.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.agent import agent_events
from backend.core.agent.future_opportunities import list_future_opportunities
from backend.db.mongo import get_db


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def build_monthly_brief_for_user(user_id: ObjectId) -> bool:
    db = get_db()

    # Dedup: ένα brief ανά μήνα (πρώτες 2 μέρες του μήνα)
    month_start = _now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    existing = await db[agent_events.COLLECTION].find_one(
        {"user_id": user_id, "kind": "monthly_brief", "created_at": {"$gte": month_start}}
    )
    if existing:
        return False

    since = _now() - timedelta(days=31)

    new_matches = await db.matches.find(
        {"user_id": user_id, "product_deleted_at": None, "matched_at": {"$gte": since}},
        {"tender_title": 1, "tender_authority_name": 1, "score": 1, "tender_source_id": 1,
         "tender_estimated_value_eur": 1},
    ).sort("score", -1).to_list(None)

    outcomes = await db.bid_outcomes.find(
        {"user_id": user_id, "submitted_at": {"$gte": since},
         "demo": {"$ne": True}}, {"won": 1}
    ).to_list(None)
    wins = sum(1 for o in outcomes if o.get("won"))

    pending_actions = await db.agent_actions.count_documents(
        {"user_id": user_id, "status": "pending"}
    )

    future = await list_future_opportunities(user_id, months=12, limit=3)
    future_items = future.get("items") or []

    if not new_matches and not outcomes and not future_items and not pending_actions:
        return False

    total_value = sum(
        float(m.get("tender_estimated_value_eur") or 0) for m in new_matches
    )

    parts: list[str] = ["📅 Ο μήνας σου με μια ματιά:"]
    parts.append(
        f"• {len(new_matches)} νέα matches"
        + (f", συνολικής αξίας €{total_value:,.0f}" if total_value else "")
        + (f" — κορυφαίο: «{(new_matches[0].get('tender_title') or '')[:80]}» "
           f"({(new_matches[0].get('tender_authority_name') or '')[:40]}, "
           f"score {round(float(new_matches[0].get('score') or 0) * 100)}%)"
           if new_matches else "")
    )
    if outcomes:
        parts.append(f"• Δήλωσες {len(outcomes)} αποτελέσματα προσφορών: {wins} νίκες, {len(outcomes) - wins} ήττες")
    if pending_actions:
        parts.append(f"• {pending_actions} ενέργειες Win Plan σε εκκρεμότητα")
    if future_items:
        fu = future_items[0]
        if fu["kind"] == "recurrence":
            parts.append(
                f"• Έρχεται: CPV {fu.get('cpv6')} του φορέα {fu.get('authority')} "
                f"σε ~{fu.get('expected_in_months')} μήνες (n={fu.get('n')} εμφανίσεις)"
            )
        else:
            parts.append(
                f"• Έρχεται: η σύμβαση «{(fu.get('title') or '')[:60]}» λήγει σε "
                f"~{fu.get('expires_in_months')} μήνες"
            )
    text = "\n".join(parts)

    evidence: list[dict[str, str]] = []
    for m in new_matches[:3]:
        if m.get("tender_source_id"):
            evidence.append({"type": "adam", "ref": str(m["tender_source_id"])})

    try:
        await agent_events.ensure_indexes()
        await agent_events.create_event(
            user_id=user_id,
            kind="monthly_brief",
            level="observation",
            text=text,
            evidence=evidence,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("monthly brief failed for user {}: {}", user_id, exc)
        return False


async def sweep_monthly_briefs() -> dict[str, int]:
    """Μηνιαίο job: brief για κάθε ενεργό χρήστη."""
    db = get_db()
    created = 0
    skipped = 0
    async for u in db.users.find({"active": True}, {"_id": 1}):
        try:
            if await build_monthly_brief_for_user(u["_id"]):
                created += 1
            else:
                skipped += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("monthly brief sweep user {} failed: {}", u["_id"], exc)
    logger.info("monthly briefs sweep: created={} skipped={}", created, skipped)
    return {"created": created, "skipped": skipped}
