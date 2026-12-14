"""Win Plans — το εκτελεστικό επίπεδο του Command Center.

Ο agent δεν απαντά απλώς «κάνε αυτό» — δημιουργεί πραγματικά αντικείμενα
εργασίας: actions με ιδιοκτήτη, προθεσμία και status, ομαδοποιημένα σε
πλάνα (ένα πλάνο ανά ευκαιρία).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.db.mongo import get_db

COLLECTION = "agent_actions"

VALID_STATUSES = ("pending", "done", "cancelled", "proposed")


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("user_id", 1), ("plan", 1), ("status", 1)])
    await db[COLLECTION].create_index([("user_id", 1), ("due_at", 1)])


async def create_win_plan(
    *,
    user_id: ObjectId,
    title: str,
    actions: list[dict[str, Any]],
    tender_id: ObjectId | None = None,
    tender_title: str | None = None,
) -> dict[str, Any]:
    """Δημιουργεί πλάνο με actions.

    Κάθε action: {"title", "owner"?, "due_days"?, "effect"?} — το effect
    συνδέει την ενέργεια με μετρητό αποτέλεσμα:
      {"kind": "readiness_delta", "delta": 0.12, "detail": "προσθήκη πιστοποιητικού"}
      {"kind": "clear_blocker", "blocker": "compliance_gaps", "detail": "..."}
    """
    db = get_db()
    now = _now()
    created: list[dict[str, Any]] = []
    plan_name = str(title or "").strip()
    for i, a in enumerate(actions):
        action_title = str(a.get("title") or "").strip()
        if not action_title:
            continue
        due_days = int(a.get("due_days") or 7)
        effect = a.get("effect")
        if isinstance(effect, dict):
            kind = str(effect.get("kind") or "")
            if kind == "readiness_delta":
                try:
                    effect = {
                        "kind": "readiness_delta",
                        "delta": round(max(0.0, min(1.0, float(effect.get("delta") or 0.0))), 2),
                        "detail": str(effect.get("detail") or ""),
                    }
                except (TypeError, ValueError):
                    effect = None
            elif kind == "clear_blocker":
                effect = {
                    "kind": "clear_blocker",
                    "blocker": str(effect.get("blocker") or ""),
                    "detail": str(effect.get("detail") or ""),
                }
            else:
                effect = None
        else:
            effect = None
        doc = {
            "user_id": user_id,
            "plan": plan_name,
            "title": action_title,
            "owner": str(a.get("owner") or "").strip() or None,
            "status": "pending",
            "due_at": now + timedelta(days=max(0, due_days)),
            "tender_id": tender_id,
            "tender_title": tender_title,
            "effect": effect,
            "created_at": now,
            "updated_at": now,
        }
        res = await db[COLLECTION].insert_one(doc)
        created.append({
            "id": str(res.inserted_id),
            "plan": plan_name,
            "title": action_title,
            "owner": doc["owner"],
            "status": doc["status"],
            "due_at": doc["due_at"],
            "tender_id": str(tender_id) if tender_id else None,
            "tender_title": tender_title,
            "effect": effect,
        })
    logger.info("win plan '{}': {} actions for user {}", plan_name, len(created), user_id)
    return {"plan": plan_name, "actions_created": len(created), "actions": created}


async def list_win_plans(user_id: ObjectId, *, include_done: bool = True) -> dict[str, Any]:
    db = get_db()
    q: dict[str, Any] = {"user_id": user_id}
    if not include_done:
        q["status"] = "pending"
    docs = (
        await db[COLLECTION].find(q).sort([("created_at", -1), ("due_at", 1)]).limit(100).to_list(None)
    )
    plans: dict[str, list[dict[str, Any]]] = {}
    for d in docs:
        item = {
            "id": str(d["_id"]),
            "title": d.get("title"),
            "owner": d.get("owner"),
            "status": d.get("status"),
            "due_at": d.get("due_at"),
            "tender_id": str(d["tender_id"]) if d.get("tender_id") else None,
            "tender_title": d.get("tender_title"),
            "effect": d.get("effect"),
        }
        plans.setdefault(d.get("plan") or "Χωρίς πλάνο", []).append(item)
    return {
        "plans": [
            {"plan": name, "actions": items,
             "pending": sum(1 for i in items if i["status"] == "pending"),
             "done": sum(1 for i in items if i["status"] == "done")}
            for name, items in plans.items()
        ]
    }


async def update_action_status(user_id: ObjectId, action_id: str, status: str) -> dict[str, Any]:
    if status not in VALID_STATUSES:
        return {"error": f"Άκυρο status: {status} (δεκτά: {', '.join(VALID_STATUSES)})"}
    db = get_db()
    res = await db[COLLECTION].update_one(
        {"_id": ObjectId(action_id), "user_id": user_id},
        {"$set": {"status": status, "updated_at": _now()}},
    )
    if res.matched_count == 0:
        return {"error": "Action not found"}
    return {"ok": True, "action_id": action_id, "status": status}
