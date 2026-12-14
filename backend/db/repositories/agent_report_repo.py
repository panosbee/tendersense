"""AI agent report repository — one document per (tender, agent kind, user)."""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, ReturnDocument

from backend.db.mongo import get_db
from backend.models.agent_report import AgentReport
from backend.models.base import utcnow

COLLECTION = "agent_reports"

_OPTIONAL_REPLACE_FIELDS = (
    "inputs_fingerprint",
    "pdf_pages",
    "pdf_chars",
    "error",
    "started_at",
    "completed_at",
    "duration_seconds",
)

_INDEXES_READY = False


async def ensure_indexes() -> None:
    """Idempotent index creation — safe to call from startup."""
    global _INDEXES_READY
    if _INDEXES_READY:
        return
    db = get_db()
    coll = db[COLLECTION]
    await coll.create_index(
        [("tender_id", ASCENDING), ("kind", ASCENDING), ("user_id", ASCENDING)],
        name="report_lookup",
    )
    await coll.create_index(
        [("status", ASCENDING), ("updated_at", DESCENDING)],
        name="status_recent",
    )
    await coll.create_index([("kind", ASCENDING), ("created_at", DESCENDING)])
    _INDEXES_READY = True


def _filter_for(report: AgentReport) -> dict[str, Any]:
    f: dict[str, Any] = {"tender_id": report.tender_id, "kind": report.kind}
    if report.user_id is not None:
        f["user_id"] = report.user_id
    else:
        f["user_id"] = None
    return f


async def upsert_report(report: AgentReport) -> dict[str, Any]:
    """Upsert by (tender_id, kind, user_id).  Newer report fully replaces older."""
    db = get_db()
    payload = report.to_mongo()
    payload.pop("_id", None)
    payload["updated_at"] = utcnow()
    set_on_insert = {"created_at": payload.pop("created_at", utcnow())}
    unset_stale = {
        field: ""
        for field in _OPTIONAL_REPLACE_FIELDS
        if field not in payload
    }
    update: dict[str, Any] = {"$set": payload, "$setOnInsert": set_on_insert}
    if unset_stale:
        update["$unset"] = unset_stale

    return await db[COLLECTION].find_one_and_update(
        _filter_for(report),
        update,
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )


async def get_report(
    tender_id: ObjectId | str,
    kind: str,
    user_id: ObjectId | str | None = None,
) -> dict[str, Any] | None:
    db = get_db()
    f: dict[str, Any] = {
        "tender_id": ObjectId(str(tender_id)),
        "kind": kind,
        "user_id": ObjectId(str(user_id)) if user_id is not None else None,
    }
    return await db[COLLECTION].find_one(f)


async def list_reports_for_tender(
    tender_id: ObjectId | str,
    user_id: ObjectId | str | None = None,
) -> list[dict[str, Any]]:
    """Reports για tender — ΜΕ user_id όταν δίνεται (tenant isolation!).

    Χωρίς user_id επιστρέφει όλα (μόνο για εσωτερικό/admin use). Το
    user-facing endpoint ΠΡΕΠΕΙ να περνά πάντα το τρέχον user.
    """
    db = get_db()
    q: dict[str, Any] = {"tender_id": ObjectId(str(tender_id))}
    # No user_id means only shared/global reports; never every user's reports.
    q["user_id"] = ObjectId(str(user_id)) if user_id is not None else None
    cursor = (
        db[COLLECTION]
        .find(q)
        .sort("updated_at", DESCENDING)
    )
    return [doc async for doc in cursor]
