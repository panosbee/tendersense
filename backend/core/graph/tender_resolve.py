"""Resolve a tender title/identifier to the user's match or tender node."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from backend.core.graph.schema import authority_node, tender_node
from backend.db.mongo import get_db


def _oid(value: Any) -> ObjectId | None:
    try:
        return ObjectId(str(value))
    except Exception:  # noqa: BLE001
        return None


def _expired(deadline: Any) -> bool:
    if not deadline:
        return False
    try:
        if isinstance(deadline, str):
            deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        return deadline < datetime.now(timezone.utc)
    except Exception:  # noqa: BLE001
        return False


def _match_payload(doc: dict[str, Any]) -> dict[str, Any]:
    deadline = doc.get("tender_deadline")
    return {
        "found": True,
        "kind": "match",
        "match_id": str(doc.get("_id") or ""),
        "match_node": "match:" + str(doc.get("_id") or ""),
        "tender_id": tender_node(
            doc.get("tender_source"), doc.get("tender_source_id")),
        "title": str(doc.get("tender_title") or doc.get("product_name") or ""),
        "authority": str(doc.get("tender_authority_name") or ""),
        "authority_id": authority_node(doc.get("tender_authority_name")),
        "score": doc.get("score"),
        "deadline": deadline,
        "expired": _expired(deadline),
        "value_eur": doc.get("tender_estimated_value_eur"),
        "source": doc.get("tender_source"),
        "source_id": doc.get("tender_source_id"),
    }


def _tender_payload(doc: dict[str, Any]) -> dict[str, Any]:
    deadline = doc.get("deadline") or doc.get("tender_deadline")
    return {
        "found": True,
        "kind": "tender",
        "match_id": None,
        "match_node": None,
        "tender_id": tender_node(doc.get("source"), doc.get("source_id")),
        "title": str(doc.get("title") or doc.get("tender_title") or ""),
        "authority": str(doc.get("authority_name") or doc.get("tender_authority_name") or ""),
        "authority_id": authority_node(
            doc.get("authority_name") or doc.get("tender_authority_name")),
        "score": None,
        "deadline": deadline,
        "expired": _expired(deadline),
        "value_eur": doc.get("estimated_value_eur") or doc.get("tender_estimated_value_eur"),
        "source": doc.get("source"),
        "source_id": doc.get("source_id"),
    }


async def resolve_tender(user_id: Any, query: str, limit: int = 5) -> dict[str, Any]:
    text = " ".join(str(query or "").split())[:220]
    if not text:
        return {"found": False, "query": text, "reason": "empty query"}
    db = get_db()
    tokens = [re.escape(token) for token in text.split() if token]
    flexible = r"\s+".join(tokens) if tokens else re.escape(text)
    pattern = {"$regex": flexible, "$options": "i"}
    uid = _oid(user_id)
    now = datetime.now(timezone.utc)
    if uid is not None:
        doc = await db["matches"].find_one(
            {
                "user_id": uid,
                "tender_deadline": {"$gte": now},
                "$or": [
                    {"tender_title": pattern},
                    {"tender_source_id": text},
                    {"product_name": pattern},
                ],
            },
            sort=[("score", -1)],
        )
        if doc:
            return _match_payload(doc)
    tender_filter = {"$or": [{"title": pattern}, {"source_id": text}]}
    doc = await db["tenders"].find_one(
        {**tender_filter, "deadline": {"$gte": now}},
        sort=[("published_at", -1)],
    )
    if not doc:
        doc = await db["tenders"].find_one(
            tender_filter,
            sort=[("published_at", -1)],
        )
    if doc:
        return _tender_payload(doc)
    return {"found": False, "query": text, "reason": "not found"}
