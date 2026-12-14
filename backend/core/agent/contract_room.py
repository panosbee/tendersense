"""Contract Room — Φάση Γ2. «Convert Winning Bid → Contract Room».

Μετά την κατακύρωση: συμβατικές υποχρεώσεις, milestones, εγγυητικές,
SLA/ποινικές, τροποποιήσεις, πληρωμές, λήξη/ανανέωση. Οι μεταβάσεις
περνάνε από τη μηχανή CONTRACT (Ε3) και γράφονται στο ledger (Ε1).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.db.mongo import get_db

COLLECTION = "contract_rooms"


class ContractRoomError(ValueError):
    pass


async def create_contract_room(
    *,
    user_id: Any,
    bid_room_id: str,
    signed_at: datetime | None = None,
    value_eur: float | None = None,
    margin_pct: float | None = None,
) -> dict[str, Any]:
    """Μετατρέπει ένα ΝΙΚΗΦΟΡΟ Bid Room σε Contract Room.

    Πηγή: bid room σε status submitted ή won — «Convert Winning Bid».
    """
    from bson import ObjectId

    db = get_db()
    if not ObjectId.is_valid(bid_room_id):
        raise ContractRoomError("Άκυρο bid_room_id")
    bid = await db["bid_rooms"].find_one({"_id": ObjectId(bid_room_id)})
    if not bid or str(bid.get("user_id")) != str(user_id):
        raise ContractRoomError("Το Bid Room δεν υπάρχει ή ανήκει σε άλλον χρήστη")
    if bid.get("status") not in ("submitted", "won"):
        raise ContractRoomError("Μόνο υποβληθέντα/κερδισμένα Bid Rooms γίνονται συμβάσεις")
    existing = await db[COLLECTION].find_one({"bid_room_id": bid_room_id})
    if existing:
        raise ContractRoomError("Υπάρχει ήδη Contract Room για αυτό το Bid Room")
    now = datetime.now(timezone.utc)
    if signed_at is not None and signed_at.tzinfo is None:
        signed_at = signed_at.replace(tzinfo=timezone.utc)
    doc = {
        "user_id": user_id,
        "bid_room_id": bid_room_id,
        "tender_id": bid.get("tender_id"),
        "title": bid.get("title")[:200],
        "authority_name": bid.get("authority_name")[:200],
        "signed_at": signed_at or now,
        "value_eur": value_eur if value_eur is not None else bid.get("estimated_value_eur"),
        "margin_pct": margin_pct,
        "status": "active",
        "obligations": [],
        "guarantees": [],
        "slas": [],
        "change_requests": [],
        "payments": [],
        "transitions": [],
        "created_at": now,
        "updated_at": now,
    }
    res = await db[COLLECTION].insert_one(doc)
    doc["id"] = str(res.inserted_id)

    from backend.core.agent.event_ledger import record_event

    await record_event(
        event_type="contract_signed",
        entity=f"contract:{doc['id']}",
        refs=[str(bid.get("tender_id") or "")],
        payload={"value_eur": doc["value_eur"], "source": "contract_room"},
        source="contract_room",
    )
    return _clean(doc)


async def list_contract_rooms(user_id: Any, limit: int = 50) -> list[dict[str, Any]]:
    db = get_db()
    cursor = db[COLLECTION].find({"user_id": user_id}).sort("created_at", -1).limit(limit)
    return [_clean(d) async for d in cursor]


async def get_contract_room(contract_id: str, user_id: Any) -> dict[str, Any]:
    from bson import ObjectId

    if not ObjectId.is_valid(contract_id):
        raise ContractRoomError("Άκυρο Contract Room id")
    db = get_db()
    doc = await db[COLLECTION].find_one({"_id": ObjectId(contract_id)})
    if not doc or str(doc.get("user_id")) != str(user_id):
        raise ContractRoomError("Το Contract Room δεν υπάρχει ή ανήκει σε άλλον χρήστη")
    return _clean(doc)


async def add_obligation(
    contract_id: str,
    user_id: Any,
    title: str,
    due_at: datetime,
) -> dict[str, Any]:
    db = get_db()
    doc = await get_contract_room(contract_id, user_id)
    if doc["status"] not in ("active", "modified"):
        raise ContractRoomError("Υποχρεώσεις προστίθενται μόνο σε ενεργή σύμβαση")
    if due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=timezone.utc)
    obligations = doc.get("obligations") or []
    obligation = {
        "id": f"o{len(obligations) + 1}",
        "title": title.strip()[:200],
        "due_at": due_at,
        "done": False,
    }
    obligations.append(obligation)
    from bson import ObjectId

    await db[COLLECTION].update_one(
        {"_id": ObjectId(contract_id)},
        {"$set": {"obligations": obligations, "updated_at": datetime.now(timezone.utc)}})
    return await get_contract_room(contract_id, user_id)


async def set_obligation_done(
    contract_id: str,
    user_id: Any,
    obligation_id: str,
    done: bool,
) -> dict[str, Any]:
    db = get_db()
    doc = await get_contract_room(contract_id, user_id)
    obligations = doc.get("obligations") or []
    found = False
    for ob in obligations:
        if ob.get("id") == obligation_id:
            ob["done"] = done
            found = True
    if not found:
        raise ContractRoomError("Η υποχρέωση δεν υπάρχει")
    from bson import ObjectId

    await db[COLLECTION].update_one(
        {"_id": ObjectId(contract_id)},
        {"$set": {"obligations": obligations, "updated_at": datetime.now(timezone.utc)}})
    return await get_contract_room(contract_id, user_id)


async def add_payment(
    contract_id: str,
    user_id: Any,
    amount_eur: float,
    invoice_no: str | None = None,
    paid_at: datetime | None = None,
) -> dict[str, Any]:
    db = get_db()
    doc = await get_contract_room(contract_id, user_id)
    if amount_eur <= 0:
        raise ContractRoomError("Το ποσό πρέπει να είναι θετικό")
    if paid_at is not None and paid_at.tzinfo is None:
        paid_at = paid_at.replace(tzinfo=timezone.utc)
    payments = doc.get("payments") or []
    payment = {
        "amount_eur": amount_eur,
        "invoice_no": (invoice_no or "").strip() or None,
        "paid_at": paid_at or datetime.now(timezone.utc),
    }
    payments.append(payment)
    from bson import ObjectId

    await db[COLLECTION].update_one(
        {"_id": ObjectId(contract_id)},
        {"$set": {"payments": payments, "updated_at": datetime.now(timezone.utc)}})

    from backend.core.agent.event_ledger import record_event
    from backend.db.repositories.organization_repo import single_org_id_for_user

    org_id = await single_org_id_for_user(user_id)
    await record_event(
        event_type="payment",
        entity=f"contract:{contract_id}",
        refs=[invoice_no or ""],
        payload={"amount_eur": amount_eur, "source": "contract_room"},
        source="contract_room", org_id=org_id, user_id=user_id,
    )
    return await get_contract_room(contract_id, user_id)


async def add_guarantee(
    contract_id: str,
    user_id: Any,
    guarantee_type: str,
    amount_eur: float,
    expires_at: datetime,
) -> dict[str, Any]:
    db = get_db()
    doc = await get_contract_room(contract_id, user_id)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    guarantees = doc.get("guarantees") or []
    guarantees.append({
        "type": guarantee_type.strip()[:100],
        "amount_eur": amount_eur,
        "expires_at": expires_at,
    })
    from bson import ObjectId

    await db[COLLECTION].update_one(
        {"_id": ObjectId(contract_id)},
        {"$set": {"guarantees": guarantees, "updated_at": datetime.now(timezone.utc)}})
    return await get_contract_room(contract_id, user_id)


async def transition_contract(
    contract_id: str,
    user_id: Any,
    to_stage: str,
    *,
    approved_by: str | None = None,
) -> dict[str, Any]:
    """Μετάβαση μέσω CONTRACT state machine (active↔modified, expiring→renewed/ended)."""
    from backend.core.agent.state_machines import CONTRACT, TransitionError

    db = get_db()
    doc = await get_contract_room(contract_id, user_id)
    from_stage = doc.get("status")
    try:
        CONTRACT.validate(from_stage, to_stage, approved_by=approved_by)
    except TransitionError as exc:
        raise ContractRoomError(str(exc))
    from bson import ObjectId

    from backend.core.agent.event_ledger import record_event

    await record_event(
        event_type="stage_transition",
        entity=f"contract:{contract_id}",
        refs=[],
        payload={"stage": to_stage, "source": "contract_room", "approved_by": approved_by},
        source="contract_room",
    )
    await db[COLLECTION].update_one(
        {"_id": ObjectId(contract_id)},
        {"$set": {"status": to_stage, "updated_at": datetime.now(timezone.utc)},
         "$push": {"transitions": {
             "from": from_stage, "to": to_stage,
             "at": datetime.now(timezone.utc), "by": approved_by}}})
    return await get_contract_room(contract_id, user_id)


def _clean(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if k == "_id":
            out["id"] = str(v)
        elif k == "user_id":
            out["user_id"] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out
