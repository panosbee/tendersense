"""Typed Action Protocol — Φάση Α, Ε4. Το «ABI» του B2G OS.

ΜΙΑ γλώσσα για όλους: agents, εργαλεία, apps και (αργότερα) τρίτους.
Κανένας agent δεν αλλάζει κρίσιμα δεδομένα — υποβάλλει δομημένη πρόταση:

    {
      "action": "REQUEST_PRICING_APPROVAL",
      "entity": "OPP-2048",
      "reason": "Gross margin below policy threshold",
      "evidence": ["PRICE-12", "COST-44"],
      "confidence": 0.91,
      "requires_human_approval": true
    }

Κύκλος ζωής: proposed → approved (άνθρωπος) → executed (καταγράφεται) —
ή rejected / expired. Όλα στο immutable ledger (audit) ως events.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from backend.db.mongo import get_db

COLLECTION = "typed_actions"

# Γνωστές ενέργειες — νέες προστίθενται εδώ (το «λεξικό» του ABI).
KNOWN_ACTIONS = {
    "REQUEST_PRICING_APPROVAL",
    "REQUEST_COMPLIANCE_REVIEW",
    "REQUEST_LEGAL_REVIEW",
    "REQUEST_BID_APPROVAL",
    "SUBMIT_OFFER",
    "LOG_DECISION",
    "NOTIFY_OWNER",
    "AUTHORITY_CONFIRM_TENDER",
    "EXTERNAL_FEEDBACK",
    "MODULE_ACTION",
}

# Ενέργειες που ΠΟΤΕ δεν εκτελούνται χωρίς ανθρώπινη έγκριση.
APPROVAL_REQUIRED = {
    "REQUEST_PRICING_APPROVAL",
    "REQUEST_BID_APPROVAL",
    "SUBMIT_OFFER",
    "AUTHORITY_CONFIRM_TENDER",
    "MODULE_ACTION",
}

STATUSES = ("proposed", "approved", "rejected", "expired", "executed")


class ActionError(ValueError):
    pass


async def propose_action(
    *,
    user_id: Any,
    action: str,
    entity: str,
    reason: str,
    evidence: list[str] | None = None,
    confidence: float | None = None,
    proposed_by: str = "system",
    expires_in_hours: int = 72,
    auto_approve: bool = False,
    payload: dict[str, Any] | None = None,
    org_id: Any | None = None,
) -> dict[str, Any]:
    """Ο agent προτείνει ενέργεια — ΠΟΤΕ δεν την εκτελεί ο ίδιος."""
    if action not in KNOWN_ACTIONS:
        raise ActionError(f"Άγνωστη ενέργεια: {action}")
    if not reason or not reason.strip():
        raise ActionError("Το reason είναι υποχρεωτικό")
    if confidence is not None and not (0.0 <= float(confidence) <= 1.0):
        raise ActionError("Το confidence πρέπει να είναι 0.0-1.0")

    now = datetime.now(timezone.utc)
    requires = action in APPROVAL_REQUIRED
    status = "approved" if (auto_approve and not requires) else "proposed"
    doc = {
        "user_id": user_id,
        "action": action,
        "entity": entity,
        "reason": reason.strip(),
        "evidence": list(evidence or []),
        "confidence": float(confidence) if confidence is not None else None,
        "requires_human_approval": requires,
        "status": status,
        "proposed_by": proposed_by,
        "payload": payload or {},
        "org_id": org_id,
        "approved_by": None,
        "approved_at": None,
        "rejected_by": None,
        "rejected_at": None,
        "executed_at": None,
        "created_at": now,
        "updated_at": now,
        "expires_at": now + timedelta(hours=expires_in_hours),
    }
    db = get_db()
    res = await db[COLLECTION].insert_one(doc)
    doc["id"] = str(res.inserted_id)

    from backend.core.agent.event_ledger import record_event
    from backend.db.repositories.organization_repo import single_org_id_for_user

    event_org_id = org_id or await single_org_id_for_user(user_id)
    await record_event(
        event_type="typed_action_proposal",
        entity=str(entity),
        refs=[],
        payload={"action": action, "status": status, "reason": reason[:200]},
        source="typed_actions", org_id=event_org_id, user_id=user_id,
    )
    return _clean(doc)


async def approve_action(
    action_id: str,
    approved_by: str,
    *,
    user_id: Any | None = None,
) -> dict[str, Any]:
    """Ανθρώπινη έγκριση — proposed → approved. Ιδιοκτησία: μόνο ο
    κάτοχος της ενέργειας την εγκρίνει."""
    db = get_db()
    doc = await db[COLLECTION].find_one({"_id": _oid(action_id)})
    if not doc:
        raise ActionError("Η ενέργεια δεν υπάρχει")
    if user_id is not None and str(doc.get("user_id")) != str(user_id):
        raise ActionError("Η ενέργεια ανήκει σε άλλον χρήστη")
    if doc.get("status") != "proposed":
        raise ActionError(f"Μόνο proposed ενέργειες εγκρίνονται (τώρα: {doc.get('status')})")
    now = datetime.now(timezone.utc)
    await db[COLLECTION].update_one(
        {"_id": _oid(action_id)},
        {"$set": {
            "status": "approved",
            "approved_by": approved_by,
            "approved_at": now,
            "updated_at": now,
        }})
    fresh = await db[COLLECTION].find_one({"_id": _oid(action_id)})
    return _clean(fresh)


async def reject_action(
    action_id: str,
    rejected_by: str,
    *,
    user_id: Any | None = None,
) -> dict[str, Any]:
    """Ανθρώπινη απόρριψη — proposed → rejected. Ιδιοκτησία: μόνο ο
    κάτοχος της ενέργειας την απορρίπτει."""
    db = get_db()
    doc = await db[COLLECTION].find_one({"_id": _oid(action_id)})
    if not doc:
        raise ActionError("Η ενέργεια δεν υπάρχει")
    if user_id is not None and str(doc.get("user_id")) != str(user_id):
        raise ActionError("Η ενέργεια ανήκει σε άλλον χρήστη")
    if doc.get("status") != "proposed":
        raise ActionError(f"Μόνο proposed ενέργειες απορρίπτονται (τώρα: {doc.get('status')})")
    now = datetime.now(timezone.utc)
    await db[COLLECTION].update_one(
        {"_id": _oid(action_id)},
        {"$set": {
            "status": "rejected",
            "rejected_by": rejected_by,
            "rejected_at": now,
            "updated_at": now,
        }})
    fresh = await db[COLLECTION].find_one({"_id": _oid(action_id)})
    return _clean(fresh)


async def expire_stale() -> int:
    """Λήξη προτάσεων που ξεπέρασαν το expires_at — proposed → expired."""
    db = get_db()
    now = datetime.now(timezone.utc)
    r = await db[COLLECTION].update_many(
        {"status": "proposed", "expires_at": {"$lt": now}},
        {"$set": {"status": "expired", "updated_at": now}})
    return r.modified_count


async def list_actions(
    user_id: Any,
    *,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    q: dict[str, Any] = {"user_id": user_id}
    if status:
        q["status"] = status
    db = get_db()
    cursor = db[COLLECTION].find(q).sort("created_at", -1).limit(limit)
    return [_clean(d) async for d in cursor]


def _oid(action_id: str):
    from bson import ObjectId

    if not ObjectId.is_valid(action_id):
        raise ActionError("Άκυρο action id")
    return ObjectId(action_id)


def _clean(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if k == "_id":
            out["id"] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out
