"""Read-only participant/competition facts for tender and intel surfaces."""
from __future__ import annotations

from typing import Any

COLLECTION = "tender_participants"


async def participant_facts(
    db: Any,
    *,
    source: str | None = None,
    source_id: str | None = None,
    tender_id: str | None = None,
    limit: int = 40,
) -> dict[str, Any]:
    clauses = []
    if source and source_id:
        clauses.append({"tender_source": source, "source_id": source_id})
    if source_id:
        clauses.append({"source_id": source_id})
    if tender_id:
        clauses.append({"tender_id": str(tender_id)})
    if not clauses:
        return {"count": 0, "winners": 0, "participants": [],
                "quality": "no_source"}
    q = {"$or": clauses}
    docs = await db[COLLECTION].find(
        q, {"name": 1, "vat": 1, "status": 1, "source_id": 1, "ada": 1},
    ).limit(limit).to_list(limit)
    counts = {"winner": 0, "participant": 0, "rejected": 0}
    rows = []
    for doc in docs:
        status = str(doc.get("status") or "participant")
        counts[status if status in counts else "participant"] += 1
        rows.append({
            "name": doc.get("name"),
            "vat": doc.get("vat"),
            "status": status,
            "ada": doc.get("ada"),
        })
    return {
        "count": len(docs),
        "winners": counts["winner"],
        "participants": counts["participant"],
        "rejected": counts["rejected"],
        "rows": rows,
        "quality": "evidence_locked" if docs else "no_participants",
    }
