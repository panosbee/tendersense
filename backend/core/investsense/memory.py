"""Οργανωσιακή Μνήμη του Κάλχα — adapted από τα memory layers του Αίολου!

Ο Κάλχας θυμάται ΤΟΝ ΟΡΓΑΝΙΣΜΟ (episodic/semantic/decision notes — όχι global
knowledge!). Ο χρήστης λέει «θυμήσου…» → remember tool. «Τι ξέρουμε…» → recall.
Οι τελευταίες μνήμες μπαίνουν αυτόματα στο context κάθε συνομιλίας.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

COLLECTION = "invest_memory"
KINDS = ("note", "fact", "decision")
DEFAULT_KIND = "note"
MAX_TEXT = 400
CONTEXT_LIMIT = 5

_KIND_LABELS = {"note": "σημείωση", "fact": "πληροφορία",
                "decision": "απόφαση"}


def normalize_memory_text(text: str, *, kind: str | None = None) -> dict[str, Any] | None:
    """Pure: καθαρισμός/οριοθέτηση. None αν κενό."""
    t = " ".join(str(text or "").split())
    if len(t) < 3:
        return None
    t = t[:MAX_TEXT]
    k = str(kind or DEFAULT_KIND).strip().lower()
    if k not in KINDS:
        k = DEFAULT_KIND
    return {"text": t, "kind": k}


def format_memories_block(items: list[dict[str, Any]]) -> str:
    """Pure: system block για τον Κάλχα (διδάσκει remember/recall + δείχνει μνήμες)."""
    header = ("🧠 ΟΡΓΑΝΩΣΙΑΚΗ ΜΝΗΜΗ (οι σημειώσεις του οργανισμού σου — "
              "χρησιμοποίησέ τις φυσικά. Αν ο χρήστης πει «θυμήσου…» κάλεσε "
              "remember · αν ρωτήσει «τι ξέρουμε/θυμάσαι…» κάλεσε recall):")
    if not items:
        return (header + "\n- (κενή για τώρα — η πρώτη σημείωση θα μείνει "
                "εδώ για πάντα!)")
    lines = [header]
    for m in items:
        kind = _KIND_LABELS.get(str(m.get("kind")), "σημείωση")
        when = m.get("created_at")
        when_s = (when.strftime("%d/%m/%Y") if isinstance(when, datetime)
                  else "")
        tag = f" [{m['company_name']}]" if m.get("company_name") else ""
        lines.append(f"- ({kind}{', ' + when_s if when_s else ''})"
                     f"{tag} {m.get('text')}")
    return "\n".join(lines)


async def add_memory(db: Any, org_id: Any, text: str, *, kind: str | None = None,
                     user_id: Any = None, company_key: str = "",
                     company_name: str = "") -> dict[str, Any] | None:
    norm = normalize_memory_text(text, kind=kind)
    if norm is None:
        return None
    # Dedup: ίδιο ακριβώς text μέσα στο τελευταίο 10λεπτο → υπάρχον!
    from datetime import timedelta
    dup = await db[COLLECTION].find_one({
        "org_id": org_id, "text": norm["text"],
        "created_at": {"$gte": datetime.now(timezone.utc)
                       - timedelta(minutes=10)}})
    if dup is not None:
        dup["_id"] = str(dup["_id"])
        dup["org_id"] = str(dup["org_id"])
        dup["user_id"] = (str(dup["user_id"])
                          if dup.get("user_id") is not None else None)
        if isinstance(dup.get("created_at"), datetime):
            dup["created_at"] = dup["created_at"].isoformat()
        return dup

    doc = {
        "org_id": org_id,
        "user_id": user_id,
        "text": norm["text"],
        "kind": norm["kind"],
        "company_key": str(company_key or ""),
        "company_name": str(company_name or ""),
        "created_at": datetime.now(timezone.utc),
    }
    res = await db[COLLECTION].insert_one(doc)
    doc["_id"] = str(res.inserted_id)           # serializable!
    doc["org_id"] = str(org_id)
    doc["user_id"] = str(user_id) if user_id is not None else None
    doc["created_at"] = doc["created_at"].isoformat()
    return doc


async def list_memories(db: Any, org_id: Any, q: str = "",
                        limit: int = 50) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"org_id": org_id}
    q = " ".join(str(q or "").split())
    if q:
        query["$or"] = [
            {"text": {"$regex": re.escape(q), "$options": "i"}},
            {"company_name": {"$regex": re.escape(q), "$options": "i"}},
        ]
    out = []
    async for d in db[COLLECTION].find(query).sort("created_at", -1) \
            .limit(max(1, min(int(limit or 50), 200))):
        d["_id"] = str(d["_id"])
        if isinstance(d.get("created_at"), datetime):
            d["created_at"] = d["created_at"].isoformat()
        for k in ("org_id", "user_id"):
            if d.get(k) is not None:
                d[k] = str(d[k])
        out.append(d)
    return out


async def recent_memories(db: Any, org_id: Any,
                          limit: int = CONTEXT_LIMIT) -> list[dict[str, Any]]:
    return await list_memories(db, org_id, limit=limit)


async def delete_memory(db: Any, org_id: Any, memory_id: str) -> bool:
    try:
        oid = ObjectId(str(memory_id))
    except Exception:  # noqa: BLE001
        return False
    res = await db[COLLECTION].delete_one({"_id": oid, "org_id": org_id})
    return bool(res.deleted_count)
