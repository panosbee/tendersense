"""Bid pipeline analytics — win-rate, pipeline stats, trend data.

Production rules:
- All endpoints require an active license.
- Data is scoped to the authenticated user.
- Aggregations run server-side on Mongo so the frontend receives compact JSON.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, Query

from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


# ── Pipeline overview ───────────────────────────────────────────────────────

@router.get("/pipeline")
async def pipeline_overview(
    days: int = Query(90, ge=7, le=730, description="Lookback window in days"),
    user: User = Depends(get_current_user),
) -> dict:
    """Return bid-pipeline counts and conversion rates for the user."""
    db = get_db()
    since = datetime.now(timezone.utc) - timedelta(days=days)

    pipeline = [
        # (stage_key, label_el, query condition)
        ("total_matched", "Matches που εντοπίστηκαν", {"matched_at": {"$gte": since}}),
        ("interested", "Ενδιαφέρον", {"user_status": "interested", "user_feedback_at": {"$gte": since}}),
        ("drafted", "Προσφορές σε εξέλιξη", {"user_status": "drafted"}),
        ("submitted", "Υποβλήθηκαν", {"user_status": "submitted", "user_feedback_at": {"$gte": since}}),
        ("won", "Κερδήθηκαν", {"user_status": "won", "user_feedback_at": {"$gte": since}}),
        ("lost", "Χάθηκαν", {"user_status": "lost", "user_feedback_at": {"$gte": since}}),
        ("dismissed", "Απορρίφθηκαν", {"user_status": "dismissed", "user_feedback_at": {"$gte": since}}),
    ]

    base = {"user_id": user.id, "product_deleted_at": None}

    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    for key, label, extra in pipeline:
        q = {**base, **extra}
        counts[key] = await db.matches.count_documents(q)
        labels[key] = label

    # Conversion rates
    total = counts.get("total_matched", 0)
    interested_val = counts.get("interested", 0)
    submitted_val = counts.get("submitted", 0)

    win_rate = round(submitted_val / max(1, total) * 100, 1) if total else 0.0
    interest_rate = round(interested_val / max(1, total) * 100, 1) if total else 0.0
    draft_to_submit_rate = round(submitted_val / max(1, counts.get("drafted", 1)) * 100, 1)

    # Total won value
    won_pipeline = [
        {"$match": {**base, "user_status": "won", "user_feedback_at": {"$gte": since}}},
        {"$group": {"_id": None, "total_eur": {"$sum": "$tender_estimated_value_eur"}, "count": {"$sum": 1}}},
    ]
    won_agg = [d async for d in db.matches.aggregate(won_pipeline)]
    won_value = won_agg[0]["total_eur"] if won_agg and won_agg[0].get("total_eur") else 0.0
    won_count = won_agg[0]["count"] if won_agg else 0

    return {
        "pipeline": {key: {"count": counts.get(key, 0), "label": labels.get(key, "")} for key, label, _extra in pipeline},
        "conversions": {
            "win_rate_pct": win_rate,
            "interest_rate_pct": interest_rate,
            "draft_to_submit_rate_pct": draft_to_submit_rate,
        },
        "total_won_value_eur": round(won_value, 2),
        "total_won_count": won_count,
        "lookback_days": days,
    }


# ── Monthly trend ───────────────────────────────────────────────────────────

@router.get("/trend")
async def monthly_trend(
    months: int = Query(12, ge=1, le=24),
    user: User = Depends(get_current_user),
) -> dict:
    """Return monthly matched / submitted / won counts for trend chart."""
    db = get_db()
    since = datetime.now(timezone.utc) - timedelta(days=months * 31)

    pipeline = [
        {"$match": {"user_id": user.id, "product_deleted_at": None, "matched_at": {"$gte": since}}},
        {"$group": {
            "_id": {"year": {"$year": "$matched_at"}, "month": {"$month": "$matched_at"}},
            "matched": {"$sum": 1},
            "submitted": {"$sum": {"$cond": [{"$eq": ["$user_status", "submitted"]}, 1, 0]}},
            "won": {"$sum": {"$cond": [{"$eq": ["$user_status", "won"]}, 1, 0]}},
        }},
        {"$sort": {"_id.year": 1, "_id.month": 1}},
    ]
    rows = [d async for d in db.matches.aggregate(pipeline)]

    months_out: list[dict[str, Any]] = []
    for row in rows:
        y, m = row["_id"]["year"], row["_id"]["month"]
        months_out.append({
            "year": int(y),
            "month": int(m),
            "label": f"{y}-{m:02d}",
            "matched": int(row.get("matched", 0)),
            "submitted": int(row.get("submitted", 0)),
            "won": int(row.get("won", 0)),
        })

    return {"months": months_out}


# ── Top authorities / competitors ───────────────────────────────────────────

@router.get("/top-authorities")
async def top_authorities(
    days: int = Query(90, ge=7, le=365),
    limit: int = Query(10, ge=1, le=30),
    user: User = Depends(get_current_user),
) -> dict:
    """Return authorities with the most matches (won opportunities)."""
    db = get_db()
    since = datetime.now(timezone.utc) - timedelta(days=days)

    pipeline = [
        {"$match": {"user_id": user.id, "product_deleted_at": None, "matched_at": {"$gte": since}}},
        {"$group": {
            "_id": "$tender_authority_name",
            "total": {"$sum": 1},
            "won": {"$sum": {"$cond": [{"$eq": ["$user_status", "won"]}, 1, 0]}},
        }},
        {"$sort": {"total": -1}},
        {"$limit": limit},
    ]
    rows = [d async for d in db.matches.aggregate(pipeline)]
    return {
        "authorities": [
            {"name": r["_id"] or "Άγνωστο", "total": int(r["total"]), "won": int(r["won"])}
            for r in rows
        ],
    }
