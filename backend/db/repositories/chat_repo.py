"""Chat session audit log — durable, reconstructable record of every agent turn.

Mirrors the DeepSeek Harness principle "model-visible means logged": every
user message, tool call, tool result, and assistant answer that reaches the
model is appended to a session document, so a conversation can be replayed,
audited, or resumed after a reload.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db

COLLECTION = "chat_sessions"
MAX_EVENTS_PER_SESSION = 400  # bounded growth — old sessions get trimmed
TRIM_TO = 300


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def upsert_session_meta(
    session_id: str,
    user_id: ObjectId,
) -> None:
    """Create the session document if it doesn't exist (idempotent)."""
    db = get_db()
    await db[COLLECTION].update_one(
        {"session_id": session_id, "user_id": user_id},
        {
            "$setOnInsert": {
                "session_id": session_id,
                "user_id": user_id,
                "created_at": _now(),
                "events": [],
                "total_cost_eur": 0.0,
            }
        },
        upsert=True,
    )


async def append_turn(
    session_id: str,
    user_id: ObjectId,
    *,
    user_message: str,
    assistant_text: str | None,
    tool_events: list[dict[str, Any]],
    usage: dict[str, Any] | None,
    error: str | None,
) -> None:
    """Append one full turn (user msg → tool calls/results → answer) to the log."""
    db = get_db()
    turn = {
        "at": _now(),
        "user_message": user_message,
        "assistant_text": assistant_text or "",
        "tools": tool_events,
        "usage": usage or {},
        "error": error,
    }
    await db[COLLECTION].update_one(
        {"session_id": session_id, "user_id": user_id},
        {
            "$push": {"events": turn},
            "$set": {"updated_at": _now()},
            "$inc": {"total_cost_eur": float((usage or {}).get("cost_eur", 0.0) or 0.0)},
        },
    )
    # Bounded growth: trim oldest events past the cap.
    await db[COLLECTION].update_one(
        {
            "session_id": session_id,
            "user_id": user_id,
            f"events.{MAX_EVENTS_PER_SESSION}": {"$exists": True},
        },
        {"$push": {"events": {"$each": [], "$slice": TRIM_TO}}},
    )


async def get_session(user_id: ObjectId, session_id: str) -> dict[str, Any] | None:
    return await get_db()[COLLECTION].find_one(
        {"session_id": session_id, "user_id": user_id}
    )


async def list_sessions(user_id: ObjectId, limit: int = 20) -> list[dict[str, Any]]:
    cursor = (
        get_db()[COLLECTION]
        .find({"user_id": user_id})
        .sort("updated_at", -1)
        .limit(limit)
    )
    out = []
    async for doc in cursor:
        out.append({
            "session_id": doc.get("session_id"),
            "created_at": doc.get("created_at"),
            "updated_at": doc.get("updated_at"),
            "turns": len(doc.get("events") or []),
            "total_cost_eur": doc.get("total_cost_eur"),
        })
    return out
