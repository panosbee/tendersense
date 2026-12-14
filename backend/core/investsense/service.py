"""InvestSense service — org-scoped CRUD (Phase 0 skeleton).

ΚΑΝΟΝΑΣ ΑΣΦΑΛΕΙΑΣ: ΚΑΘΕ query περιέχει ``org_id`` στο filter — η απομόνωση
είναι by construction, όχι by convention. Δεν υπάρχει τρόπος να διαβαστεί/
γραφτεί object άλλου org μέσω αυτού του module.
"""
from __future__ import annotations

from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db

COLLECTION_CLIENTS = "invest_advisory_clients"
COLLECTION_MANDATES = "invest_mandates"


def _oid(value: str | ObjectId) -> ObjectId:
    if isinstance(value, ObjectId):
        return value
    if not ObjectId.is_valid(value):
        raise ValueError(f"invalid ObjectId: {value!r}")
    return ObjectId(value)


# ── Advisory clients ───────────────────────────────────────────────────────
async def create_client(org_id: ObjectId, *, name: str, vat: str | None = None,
                        contact_name: str | None = None,
                        contact_email: str | None = None,
                        notes: str | None = None) -> dict[str, Any]:
    from backend.models.base import utcnow

    doc = {
        "_id": ObjectId(),
        "org_id": org_id,
        "name": name.strip(),
        "vat": vat, "contact_name": contact_name,
        "contact_email": contact_email,
        "status": "active", "notes": notes,
        "created_at": utcnow(), "updated_at": utcnow(),
    }
    await get_db()[COLLECTION_CLIENTS].insert_one(doc)
    return doc


async def list_clients(org_id: ObjectId, *,
                       include_archived: bool = False) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"org_id": org_id}
    if not include_archived:
        query["status"] = {"$ne": "archived"}
    cursor = get_db()[COLLECTION_CLIENTS].find(query).sort("name", 1)
    return [doc async for doc in cursor]


async def get_client(org_id: ObjectId, client_id: str | ObjectId) -> dict[str, Any] | None:
    try:
        oid = _oid(client_id)
    except ValueError:
        return None
    return await get_db()[COLLECTION_CLIENTS].find_one(
        {"_id": oid, "org_id": org_id})


async def update_client(org_id: ObjectId, client_id: str | ObjectId,
                        **fields: Any) -> bool:
    from backend.models.base import utcnow

    try:
        oid = _oid(client_id)
    except ValueError:
        return False
    clean = {k: v for k, v in fields.items() if v is not None}
    if not clean:
        return False
    clean["updated_at"] = utcnow()
    res = await get_db()[COLLECTION_CLIENTS].update_one(
        {"_id": oid, "org_id": org_id}, {"$set": clean})
    return res.modified_count > 0


async def delete_client(org_id: ObjectId, client_id: str | ObjectId) -> bool:
    """Πλήρης διαγραφή πελάτη + των mandates του (χωρίς orphan records)."""
    try:
        oid = _oid(client_id)
    except ValueError:
        return False
    db = get_db()
    await db[COLLECTION_MANDATES].delete_many(
        {"org_id": org_id, "client_id": oid})
    res = await db[COLLECTION_CLIENTS].delete_one(
        {"_id": oid, "org_id": org_id})
    return res.deleted_count > 0


async def archive_client(org_id: ObjectId, client_id: str | ObjectId) -> bool:
    from backend.models.base import utcnow

    try:
        oid = _oid(client_id)
    except ValueError:
        return False
    res = await get_db()[COLLECTION_CLIENTS].update_one(
        {"_id": oid, "org_id": org_id},
        {"$set": {"status": "archived", "updated_at": utcnow()}})
    return res.modified_count > 0


# ── Investment mandates ────────────────────────────────────────────────────
async def create_mandate(org_id: ObjectId, *, client_id: str | ObjectId,
                         title: str, sectors: list[str] | None = None,
                         ticket_min_eur: float | None = None,
                         ticket_max_eur: float | None = None,
                         geographies: list[str] | None = None,
                         notes: str | None = None) -> dict[str, Any]:
    from backend.models.base import utcnow

    # Ο client ΠΡΕΠΕΙ να ανήκει στο ίδιο org — αλλιώς cross-org reference.
    client = await get_client(org_id, client_id)
    if client is None:
        raise ValueError("client not found in this organization")
    doc = {
        "_id": ObjectId(),
        "org_id": org_id,
        "client_id": client["_id"],
        "title": title.strip(),
        "sectors": sectors or [],
        "ticket_min_eur": ticket_min_eur,
        "ticket_max_eur": ticket_max_eur,
        "geographies": geographies or [],
        "status": "draft", "notes": notes,
        "created_at": utcnow(), "updated_at": utcnow(),
    }
    await get_db()[COLLECTION_MANDATES].insert_one(doc)
    return doc


async def list_mandates(org_id: ObjectId, *,
                        client_id: str | ObjectId | None = None
                        ) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"org_id": org_id}
    if client_id is not None:
        try:
            query["client_id"] = _oid(client_id)
        except ValueError:
            return []
    cursor = get_db()[COLLECTION_MANDATES].find(query).sort("created_at", -1)
    return [doc async for doc in cursor]


async def get_mandate(org_id: ObjectId, mandate_id: str | ObjectId
                      ) -> dict[str, Any] | None:
    try:
        oid = _oid(mandate_id)
    except ValueError:
        return None
    return await get_db()[COLLECTION_MANDATES].find_one(
        {"_id": oid, "org_id": org_id})


async def update_mandate(org_id: ObjectId, mandate_id: str | ObjectId,
                         **fields: Any) -> bool:
    from backend.models.base import utcnow

    try:
        oid = _oid(mandate_id)
    except ValueError:
        return False
    clean = {k: v for k, v in fields.items() if v is not None}
    if not clean:
        return False
    clean["updated_at"] = utcnow()
    res = await get_db()[COLLECTION_MANDATES].update_one(
        {"_id": oid, "org_id": org_id}, {"$set": clean})
    return res.modified_count > 0


async def archive_mandate(org_id: ObjectId, mandate_id: str | ObjectId) -> bool:
    """Κλείσιμο mandate (status=closed) — soft delete org-scoped."""
    from backend.models.base import utcnow

    try:
        oid = _oid(mandate_id)
    except ValueError:
        return False
    res = await get_db()[COLLECTION_MANDATES].update_one(
        {"_id": oid, "org_id": org_id},
        {"$set": {"status": "closed", "updated_at": utcnow()}})
    return res.modified_count > 0
