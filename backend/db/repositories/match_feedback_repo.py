"""Feedback events — append-only log αλλαγών ``user_status`` στα matches.

Κάθε ΠΡΑΓΜΑΤΙΚΗ αλλαγή status (new→interested, interested→dismissed,
dismissed→new = ανάκληση κ.λπ.) καταγράφεται με το context της στιγμής
(score, gate decision/confidence). Είναι το dataset για τον μελλοντικό
LTR matcher — ΠΟΤΕ δεν στέλνεται σε τρίτους, δεν περιέχει ονόματα πελατών.

Το υπάρχον few-shot learning (match_gate_feedback) μένει ως έχει και
συνεχίζει να διαβάζει το τρέχον status.
"""
from __future__ import annotations

from typing import Any

from backend.db.mongo import get_db
from backend.models.base import utcnow

COLLECTION = "match_feedback_events"


def build_event_doc(
    *,
    user_id: Any,
    match: dict[str, Any],
    prev_status: str | None,
    new_status: str | None,
) -> dict[str, Any] | None:
    """Pure — doc αλλαγής ή ``None`` όταν δεν άλλαξε τίποτα (μηδέν θόρυβος)."""
    if not new_status or new_status == prev_status:
        return None
    return {
        "user_id": user_id,
        "match_id": match.get("_id"),
        "product_id": match.get("product_id"),
        "tender_id": match.get("tender_id"),
        "tender_source": match.get("tender_source"),
        "tender_source_id": match.get("tender_source_id"),
        "prev_status": prev_status,
        "new_status": new_status,
        "score": match.get("score"),
        "ai_gate_decision": match.get("ai_gate_decision"),
        "ai_gate_confidence": match.get("ai_gate_confidence"),
        "created_at": utcnow(),
    }


async def record_event(
    *,
    user_id: Any,
    match: dict[str, Any],
    prev_status: str | None,
    new_status: str | None,
) -> dict[str, Any] | None:
    """Γράφει το event — ``None`` (καμία εγγραφή) αν δεν άλλαξε το status."""
    doc = build_event_doc(
        user_id=user_id, match=match,
        prev_status=prev_status, new_status=new_status,
    )
    if doc is None:
        return None
    await get_db()[COLLECTION].insert_one(dict(doc))
    return doc
