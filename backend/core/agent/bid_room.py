"""Bid Room — Φάση Γ1. «Convert Opportunity → Bid Room».

Ο επιχειρησιακός χώρος προσφοράς: ομάδα με ρόλους, workback από την
προθεσμία, εργασίες με εξαρτήσεις, μεταβάσεις με έγκριση (Ε3) και
πλήρες audit στο ledger (Ε1). Οι agents προτείνουν — ο άνθρωπος
αποφασίζει και εκτελεί.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from backend.db.mongo import get_db

COLLECTION = "bid_rooms"

TEAM_ROLES = ("owner", "bid_manager", "reviewer", "observer")

DEFAULT_WORKBACK = [
    ("Προετοιμασία φακέλου συμμόρφωσης", -5, "bid_manager"),
    ("Συγκέντρωση δικαιολογητικών", -4, "bid_manager"),
    ("Οριστικοποίηση τεχνικής προσφοράς", -3, "reviewer"),
    ("Έγκριση εμπορικής προσφοράς", -2, "owner"),
    ("Εσωτερικός έλεγχος & υπογραφές", -1, "owner"),
    ("Υποβολή προσφοράς", 0, "owner"),
]


class BidRoomError(ValueError):
    pass


def build_workback(deadline: datetime) -> list[dict[str, Any]]:
    """Ντετερμινιστικό workback: milestones με due_at πίσω από το deadline."""
    tasks = []
    for idx, (title, offset_days, role) in enumerate(DEFAULT_WORKBACK):
        due = deadline + timedelta(days=offset_days)
        tasks.append({
            "id": f"t{idx + 1}",
            "title": title,
            "role": role,
            "due_at": due,
            "done": False,
            "depends_on": [] if idx == 0 else [f"t{idx}"],
        })
    return tasks


async def create_bid_room(
    *,
    user_id: Any,
    tender_id: str,
    title: str,
    authority_name: str,
    deadline: datetime | None,
    estimated_value_eur: float | None = None,
    team: list[dict[str, str]] | None = None,
    template_id: str | None = None,
    cpv_codes: list[str] | None = None,
    tenant_id: Any | None = None,
) -> dict[str, Any]:
    """Δημιουργία Bid Room (status=draft) για έναν διαγωνισμό.

    v2: template (explicit ή auto από CPV) → sections/checklist/workback.
    """
    from backend.core.agent.bid_templates import (
        get_template,
        pick_template_for_cpv,
        template_checklist,
        template_sections,
        template_workback,
    )

    db = get_db()
    existing = await db[COLLECTION].find_one(
        {"user_id": user_id, "tender_id": tender_id, "status": {"$ne": "cancelled"}})
    if existing:
        raise BidRoomError("Υπάρχει ήδη Bid Room για αυτόν τον διαγωνισμό")
    now = datetime.now(timezone.utc)
    deadline = deadline or (now + timedelta(days=30))
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    # 📋 Template (explicit ή auto από CPV roots) — sections/checklist/workback
    tpl_key = template_id or pick_template_for_cpv(cpv_codes)
    tpl = await get_template(db, user_id, tpl_key) or {
        "id": "generic", "sections": [], "checklist": [], "workback": []}
    doc = {
        "user_id": user_id,
        "tenant_id": tenant_id or user_id,
        "tender_id": tender_id,
        "title": title[:200],
        "authority_name": authority_name[:200],
        "deadline": deadline,
        "estimated_value_eur": estimated_value_eur,
        "team": list(team or []),
        "status": "draft",
        "workback": template_workback(tpl, deadline, DEFAULT_WORKBACK),
        "template_id": tpl.get("id"),
        "sections": template_sections(tpl),
        "checklist": template_checklist(tpl),
        "bid_decision": None,
        "created_by": str(user_id),
        "created_at": now,
        "updated_at": now,
        "transitions": [],
    }
    res = await db[COLLECTION].insert_one(doc)
    doc["id"] = str(res.inserted_id)
    return _clean(doc)


async def list_bid_rooms(user_id: Any, limit: int = 50) -> list[dict[str, Any]]:
    db = get_db()
    cursor = db[COLLECTION].find({"user_id": user_id}).sort("created_at", -1).limit(limit)
    return [_clean(d) async for d in cursor]


async def list_bid_rooms_all(limit: int = 100) -> list[dict[str, Any]]:
    """Admin: όλα τα Bid Rooms όλων των χρηστών, με owner email.

    Μόνο για διαχείριση/παρακολούθηση — η απομόνωση των mutations ανά
    χρήστη παραμένει (get/team/tasks/transition ελέγχουν ownership).
    """
    from bson import ObjectId

    db = get_db()
    cursor = db[COLLECTION].find({}).sort("created_at", -1).limit(limit)
    docs = [_clean(d) async for d in cursor]
    uids = []
    for d in docs:
        uid = d.get("user_id")
        if uid and ObjectId.is_valid(str(uid)):
            uids.append(ObjectId(str(uid)))
    emails: dict[str, str] = {}
    if uids:
        async for u in db["users"].find({"_id": {"$in": uids}}, {"email": 1}):
            emails[str(u["_id"])] = u.get("email") or ""
    for d in docs:
        d["owner_email"] = emails.get(str(d.get("user_id")))
    return docs


async def get_bid_room(bid_room_id: str, user_id: Any) -> dict[str, Any]:
    from bson import ObjectId

    if not ObjectId.is_valid(bid_room_id):
        raise BidRoomError("Άκυρο Bid Room id")
    db = get_db()
    doc = await db[COLLECTION].find_one({"_id": ObjectId(bid_room_id)})
    if not doc or str(doc.get("user_id")) != str(user_id):
        raise BidRoomError("Το Bid Room δεν υπάρχει ή ανήκει σε άλλον χρήστη")
    return _clean(doc)


async def set_team(bid_room_id: str, user_id: Any, team: list[dict[str, str]]) -> dict[str, Any]:
    db = get_db()
    doc = await get_bid_room(bid_room_id, user_id)
    if doc["status"] not in ("draft",):
        raise BidRoomError("Η ομάδα ορίζεται μόνο σε draft")
    cleaned = []
    for member in team:
        name = (member.get("name") or "").strip()[:120]
        role = member.get("role") or "reviewer"
        if role not in TEAM_ROLES:
            role = "reviewer"
        if name:
            cleaned.append({"name": name, "role": role})
    from bson import ObjectId

    await db[COLLECTION].update_one(
        {"_id": ObjectId(bid_room_id)},
        {"$set": {"team": cleaned, "updated_at": datetime.now(timezone.utc)}})
    return await get_bid_room(bid_room_id, user_id)


async def set_task_done(
    bid_room_id: str, user_id: Any, task_id: str, done: bool,
) -> dict[str, Any]:
    db = get_db()
    doc = await get_bid_room(bid_room_id, user_id)
    workback = doc.get("workback") or []
    found = False
    for task in workback:
        if task.get("id") == task_id:
            # εξαρτήσεις: δεν ολοκληρώνεται πριν τις προηγούμενες
            if done and any(
                not any(t.get("id") == dep and t.get("done") for t in workback)
                for dep in (task.get("depends_on") or [])
            ):
                raise BidRoomError("Ολοκλήρωσε πρώτα τις προηγούμενες εργασίες")
            task["done"] = done
            found = True
    if not found:
        raise BidRoomError("Η εργασία δεν υπάρχει")
    from bson import ObjectId

    await db[COLLECTION].update_one(
        {"_id": ObjectId(bid_room_id)},
        {"$set": {"workback": workback, "updated_at": datetime.now(timezone.utc)}})
    return await get_bid_room(bid_room_id, user_id)


async def transition_bid_room(
    bid_room_id: str,
    user_id: Any,
    to_stage: str,
    *,
    approved_by: str | None = None,
) -> dict[str, Any]:
    """Μετάβαση μέσω state machine (Ε3) — με έγκριση όπου απαιτείται."""
    from backend.core.agent.state_machines import BID_ROOM, TransitionError

    db = get_db()
    doc = await get_bid_room(bid_room_id, user_id)
    from_stage = doc.get("status")
    try:
        BID_ROOM.validate(from_stage, to_stage, approved_by=approved_by)
    except TransitionError as exc:
        raise BidRoomError(str(exc))
    from bson import ObjectId

    from backend.core.agent.event_ledger import record_event

    await record_event(
        event_type="stage_transition",
        entity=f"bidroom:{bid_room_id}",
        refs=[doc.get("tender_id") or ""],
        payload={"stage": to_stage, "source": "bid_room", "approved_by": approved_by},
        source="bid_room",
    )
    transition = {
        "from": from_stage, "to": to_stage, "at": datetime.now(timezone.utc),
        "by": approved_by,
    }
    await db[COLLECTION].update_one(
        {"_id": ObjectId(bid_room_id)},
        {"$set": {"status": to_stage, "updated_at": datetime.now(timezone.utc)},
         "$push": {"transitions": transition}})
    return await get_bid_room(bid_room_id, user_id)


def _clean(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if k == "_id":
            out["id"] = str(v)
        elif k in ("user_id", "tenant_id", "created_by", "org_id"):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out

# ── v2: auto-fill compliance, versions ──────────────────────────────────
async def _room_or_raise(db: Any, room_id: str, user_id: Any) -> dict:
    from bson import ObjectId

    if not ObjectId.is_valid(room_id):
        raise BidRoomError("Άκυρο Bid Room id")
    doc = await db[COLLECTION].find_one({"_id": ObjectId(room_id)})
    if not doc or str(doc.get("user_id")) != str(user_id):
        raise BidRoomError("Το Bid Room δεν ανήκει στον χρήστη")
    return doc


def _norm_status(value: Any) -> str:
    s = str(value or "").strip().lower()
    if s in ("covered", "ok", "compliant", "full"):
        return "covered"
    if s in ("missing", "gap", "blocked", "no"):
        return "missing"
    return "needs_review"


def _rows_from_payload(payload: Any, depth: int = 0) -> list[dict]:
    if depth > 4:
        return []
    if isinstance(payload, str):
        try:
            import json

            payload = json.loads(payload)
        except Exception:  # noqa: BLE001
            return []
    out: list[dict] = []
    if isinstance(payload, dict):
        for key in ("rows", "requirements", "matrix", "items", "checks",
                    "compliance", "results"):
            v = payload.get(key)
            if isinstance(v, list):
                for r in v:
                    if isinstance(r, dict):
                        req = (r.get("requirement") or r.get("name")
                               or r.get("title") or r.get("text"))
                        if req:
                            out.append({
                                "requirement": str(req),
                                "status": _norm_status(r.get("status")),
                                "evidence": r.get("evidence") or [],
                            })
        if not out:
            for v in payload.values():
                out.extend(_rows_from_payload(v, depth + 1))
    elif isinstance(payload, list):
        for r in payload:
            out.extend(_rows_from_payload(r, depth + 1))
    return out


async def autofill_compliance(room_id: str, user_id: Any) -> dict[str, Any]:
    """🔄 Auto-fill checklist από cached Compliance Matrix (evidence-linked)."""
    db = get_db()
    room = await _room_or_raise(db, room_id, user_id)
    rep = await db["agent_reports"].find_one(
        {"tender_id": room.get("tender_id"), "kind": "compliance_matrix",
         "user_id": user_id}, sort=[("created_at", -1)])
    if not rep:
        return {"ok": False,
                "reason": ("Δεν υπάρχει ανάλυση συμμόρφωσης για τον "
                           "διαγωνισμό — τρέξε πρώτα Compliance Matrix.")}
    payload = (rep.get("content") or rep.get("payload")
               or rep.get("parsed") or rep.get("data") or {})
    rows = _rows_from_payload(payload)
    if not rows:
        return {"ok": False,
                "reason": "Η ανάλυση δεν περιέχει rows συμμόρφωσης."}
    checklist = list(room.get("checklist") or [])
    added = 0
    for r in rows:
        req = str(r.get("requirement") or "").strip()[:300]
        if not req:
            continue
        match = next((c for c in checklist
                      if str(c.get("requirement") or "").strip().lower()
                      == req.lower()), None)
        if match:
            match["status"] = r["status"]
            if r.get("evidence"):
                match["evidence"] = r["evidence"]
        else:
            checklist.append({
                "code": f"cf{len(checklist) + 1}",
                "requirement": req,
                "status": r["status"],
                "evidence": r.get("evidence") or [],
                "source": "compliance_matrix",
            })
            added += 1
    await db[COLLECTION].update_one(
        {"_id": room["_id"]},
        {"$set": {"checklist": checklist, "updated_at": datetime.now(
            timezone.utc)}})
    return {"ok": True, "added": added, "total": len(checklist),
            "checklist": checklist}


async def snapshot_room(room_id: str, user_id: Any,
                        note: str = "") -> dict[str, Any]:
    """📸 Αποθήκευση version snapshot της προσφοράς."""
    db = get_db()
    room = await _room_or_raise(db, room_id, user_id)
    last = await db["bid_room_versions"].find_one(
        {"room_id": room_id}, sort=[("version", -1)])
    version = int((last or {}).get("version") or 0) + 1
    now = datetime.now(timezone.utc)
    snap = {
        "room_id": room_id, "user_id": user_id, "version": version,
        "note": str(note or "")[:300], "status": room.get("status"),
        "template_id": room.get("template_id"),
        "sections": room.get("sections") or [],
        "checklist": room.get("checklist") or [],
        "workback": room.get("workback") or [],
        "team": room.get("team") or [],
        "bid_decision": room.get("bid_decision"),
        "created_at": now,
    }
    res = await db["bid_room_versions"].insert_one(snap)
    snap["id"] = str(res.inserted_id)
    return _clean(snap)


async def list_versions(room_id: str, user_id: Any) -> dict[str, Any]:
    db = get_db()
    await _room_or_raise(db, room_id, user_id)
    rows: list[dict] = []
    async for d in db["bid_room_versions"].find(
            {"room_id": room_id},
            {"_id": 1, "version": 1, "note": 1, "status": 1,
             "created_at": 1}).sort("version", -1).limit(50):
        d["id"] = str(d.pop("_id"))
        rows.append(_clean(d))
    return {"items": rows, "n": len(rows)}


async def get_version(room_id: str, user_id: Any,
                      version: int) -> dict[str, Any]:
    db = get_db()
    await _room_or_raise(db, room_id, user_id)
    d = await db["bid_room_versions"].find_one(
        {"room_id": room_id, "version": int(version)})
    if not d:
        raise BidRoomError("Η έκδοση δεν βρέθηκε")
    d["id"] = str(d.pop("_id"))
    return _clean(d)
