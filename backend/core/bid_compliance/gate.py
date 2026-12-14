from __future__ import annotations

from datetime import date, datetime
from typing import Any

from bson import ObjectId

from backend.core.company_knowledge.service import tenant_id_for
from backend.db.mongo import get_db

STATUS_REASON = {
    "missing": "Δεν βρέθηκε επαρκές ή συνδεδεμένο αποδεικτικό.",
    "needs_review": "Υπάρχει candidate evidence αλλά δεν έχει εγκριθεί.",
    "non_compliant": "Έχει καταχωρηθεί μη συμμόρφωση.",
}


def _iso(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _status_explanation(status: str) -> str:
    return STATUS_REASON.get(
        status, "Δεν έχει ολοκληρωθεί ο έλεγχος της απαίτησης.")


async def build_export_gate(user: Any, tender_id: str,
                            org: dict[str, Any] | None = None,
                            db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    try:
        tender_oid = ObjectId(str(tender_id))
    except Exception:  # noqa: BLE001
        return {
            "ready": False,
            "reason": "invalid_tender",
            "message": "Μη έγκυρο tender id.",
            "blocking": [],
        }
    room = await db["bid_rooms"].find_one(
        {"user_id": user.id, "tender_id": str(tender_oid), "status": {"$ne": "cancelled"}},
        sort=[("updated_at", -1)],
    )
    if not room:
        return {
            "ready": False,
            "reason": "no_bid_room",
            "message": (
                "Η εξαγωγή μπλοκάρει γιατί δεν υπάρχει ενεργό Bid Room για αυτόν "
                "τον διαγωνισμό. Δημιούργησε Bid Room, εξήγαγε απαιτήσεις και "
                "ολοκλήρωσε το compliance."
            ),
            "next_step": "Δημιουργία Bid Room",
            "bid_room_url": "/bid-rooms",
            "blocking": [],
        }
    tenant_id = ObjectId(str(room.get("tenant_id") or user.id))
    requirements = await db["tender_requirements"].find({
        "tenant_id": tenant_id,
        "bid_id": room["_id"],
        "status": {"$ne": "superseded"},
    }).to_list(2000)
    mandatory = [row for row in requirements if row.get("mandatory")]
    if not mandatory:
        return {
            "ready": False,
            "reason": "no_requirements",
            "bid_room_id": str(room["_id"]),
            "bid_room_url": "/bid-rooms",
            "message": (
                "Η εξαγωγή μπλοκάρει γιατί δεν έχουν εξαχθεί υποχρεωτικές "
                "απαιτήσεις. Άνοιξε το Bid Room και πάτησε «Εξαγωγή»."
            ),
            "blocking": [],
        }
    assessments = await db["bid_compliance_assessments"].find({
        "tenant_id": tenant_id,
        "bid_id": room["_id"],
    }).to_list(2000)
    by_requirement = {row.get("requirement_id"): row for row in assessments}
    blocking = []
    counts = {"verified": 0, "needs_review": 0, "missing": 0, "non_compliant": 0}
    for requirement in mandatory:
        assessment = by_requirement.get(requirement["_id"])
        status = (assessment or {}).get("status") or "missing"
        if status not in counts:
            status = "missing"
        if status != "verified":
            blocking.append({
                "requirement_id": str(requirement["_id"]),
                "source_key": requirement.get("source_key") or "",
                "category": requirement.get("category") or "other",
                "stage": requirement.get("stage") or "participation",
                "text": str(requirement.get("text") or "")[:300],
                "status": status,
                "why": _status_explanation(status),
                "action": (assessment or {}).get("action") or (
                    "Συμπλήρωσε το evidence και ολοκλήρωσε τον έλεγχο."),
                "owner_role": (assessment or {}).get("owner_role") or "bid_manager",
                "due_at": _iso((assessment or {}).get("due_at")),
            })
        counts[status] = counts.get(status, 0) + 1
    ready = not blocking
    if ready:
        message = (
            f"Το export είναι έτοιμο: {counts['verified']}/{len(mandatory)} "
            "υποχρεωτικές απαιτήσεις είναι VERIFIED."
        )
    else:
        message = (
            f"Η εξαγωγή μπλοκάρει: {len(blocking)} από {len(mandatory)} "
            "υποχρεωτικές απαιτήσεις δεν είναι VERIFIED. "
            f"Missing: {counts.get('missing', 0)}, Needs review: {counts.get('needs_review', 0)}, "
            f"Non-compliant: {counts.get('non_compliant', 0)}."
        )
    return {
        "ready": ready,
        "reason": "ready" if ready else "mandatory_not_verified",
        "bid_room_id": str(room["_id"]),
        "bid_room_url": "/bid-rooms",
        "message": message,
        "counts": counts,
        "mandatory": len(mandatory),
        "blocking": blocking[:60],
    }
