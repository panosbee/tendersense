"""Today Cockpit — Φάση Γ3. Η κορυφή του Revenue OS.

Μόνο ό,τι χρειάζεται η ΔΙΟΙΚΗΣΗ:
- τι θέλει απόφαση (pending approvals),
- τι κινδυνεύει (deadlines, expiring contracts),
- τι αλλάζει έσοδα (συμβάσεις, πληρωμές, περιθώρια),
- τι άλλαξε στον πυρήνα (events 24h).
Ντετερμινιστικό από cached δεδομένα — χωρίς LLM.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends

from backend.db.mongo import get_db
from backend.db.repositories import match_repo
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/cockpit", tags=["cockpit"])


@router.get("")
async def cockpit_view(user: User = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db()
    now = datetime.now(timezone.utc)
    uid = user.id

    # ── 1. Τι θέλει απόφαση ──
    pending_actions = await db["typed_actions"].count_documents(
        {"user_id": uid, "status": "proposed"})
    pending_bid_approvals = await db["bid_rooms"].count_documents(
        {"user_id": uid, "status": "plan_ready"})
    expired_actions = await db["typed_actions"].count_documents(
        {"user_id": uid, "status": "expired"})

    # ── 2. Τι κινδυνεύει ──
    matches, _ = await match_repo.list_for_user(
        uid, user_status=None, min_score=0.0, tender_id=None, limit=500, skip=0)
    soon = now + timedelta(days=7)
    at_risk_deadlines = 0
    tender_ids = [m.get("tender_id") for m in matches]
    bids: dict[Any, dict] = {}
    if tender_ids:
        cursor = db["agent_reports"].find({
            "tender_id": {"$in": tender_ids},
            "kind": "bid_no_bid",
            "user_id": uid,
            "status": "completed",
        })
        async for d in cursor:
            bids.setdefault(d.get("tender_id"), d)
    for m in matches:
        deadline = m.get("tender_deadline")
        if isinstance(deadline, datetime):
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            if deadline <= soon and not (bids.get(m.get("tender_id")) or {}).get("payload"):
                at_risk_deadlines += 1

    expiring_soon = await db["contract_rooms"].count_documents(
        {"user_id": uid, "status": "expiring"})
    # εγγυητικές που λήγουν σε <90 ημέρες
    horizon = now + timedelta(days=90)
    guarantees_soon = 0
    cursor = db["contract_rooms"].find(
        {"user_id": uid, "status": {"$in": ["active", "modified", "expiring", "renewed"]}},
        {"guarantees": 1})
    async for c in cursor:
        for g in (c.get("guarantees") or []):
            exp = g.get("expires_at")
            if isinstance(exp, datetime) and now <= exp <= horizon:
                guarantees_soon += 1

    # ── 3. Τι αλλάζει έσοδα ──
    cursor = db["contract_rooms"].find(
        {"user_id": uid, "status": {"$in": ["active", "modified", "expiring", "renewed"]}},
        {"value_eur": 1, "payments": 1, "margin_pct": 1})
    total_value = 0.0
    total_paid = 0.0
    contracts_count = 0
    async for c in cursor:
        contracts_count += 1
        v = c.get("value_eur")
        if isinstance(v, (int, float)):
            total_value += float(v)
        for p in (c.get("payments") or []):
            amt = p.get("amount_eur")
            if isinstance(amt, (int, float)):
                total_paid += float(amt)

    # ── 4. Pipeline ──
    bid_stages: dict[str, int] = {}
    cursor = db["bid_rooms"].aggregate([
        {"$match": {"user_id": uid}},
        {"$group": {"_id": "$status", "n": {"$sum": 1}}},
    ])
    async for row in cursor:
        bid_stages[str(row.get("_id"))] = int(row.get("n") or 0)

    # ── 5. Τι άλλαξε στον πυρήνα (24h) ──
    from backend.core.agent.event_ledger import events_since_stats, hours_ago

    core_stats = await events_since_stats(hours_ago(24))

    return {
        "generated_at": now.isoformat(),
        "decisions": {
            "pending_actions": pending_actions,
            "pending_bid_approvals": pending_bid_approvals,
            "expired_actions": expired_actions,
        },
        "risk": {
            "deadlines_7d_without_decision": at_risk_deadlines,
            "contracts_expiring": expiring_soon,
            "guarantees_90d": guarantees_soon,
        },
        "revenue": {
            "active_contracts": contracts_count,
            "total_value_eur": round(total_value, 2),
            "total_paid_eur": round(total_paid, 2),
            "outstanding_eur": round(max(0.0, total_value - total_paid), 2),
        },
        "pipeline": {
            "bid_rooms": bid_stages,
        },
        "core_24h": core_stats,
    }
