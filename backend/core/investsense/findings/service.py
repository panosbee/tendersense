"""Persistence and query service for intel findings."""

from __future__ import annotations

from typing import Any

from bson import ObjectId

from backend.core.investsense.findings.engines.cash_stress import (
    build_cash_stress_finding,
    collect_cash_stress_inputs,
)
from backend.core.investsense.findings.engines.conflict_of_interest import (
    build_conflict_finding,
    collect_conflict_inputs,
)
from backend.core.investsense.findings.engines.pre_tender import (
    build_pre_tender_finding,
    build_pre_tender_from_candidates,
    collect_pre_tender_inputs,
)
from backend.core.investsense.findings.models import (
    COLLECTION,
    FINDING_TYPES,
    SEVERITIES,
    STATUSES,
    dedup_key,
    now_utc,
    serialize_finding,
    validate_finding,
)
from backend.core.investsense.findings.subjects import subject_vats


def _oid(value: str | ObjectId) -> ObjectId:
    if isinstance(value, ObjectId):
        return value
    if not ObjectId.is_valid(str(value or "")):
        raise ValueError("invalid finding id")
    return ObjectId(str(value))


async def upsert_finding(
    db: Any, finding: dict[str, Any], *, force: bool = False,
) -> tuple[dict[str, Any], bool]:
    validate_finding(finding)
    org_id = finding["org_id"]
    existing = await db[COLLECTION].find_one({
        "org_id": org_id,
        "dedup_key": finding["dedup_key"],
    })
    if existing and existing.get("status") in ("dismissed", "closed") and not force:
        return existing, False

    now = now_utc()
    finding["updated_at"] = now
    finding["valid_from"] = finding.get("valid_from") or now
    finding["valid_to"] = None
    if existing:
        update = {
            key: value for key, value in finding.items()
            if key not in ("created_at", "status", "feedback", "outcome")
        }
        update["updated_at"] = now
        if force:
            update["status"] = "new"
        await db[COLLECTION].update_one(
            {"_id": existing["_id"], "org_id": org_id},
            {"$set": update},
        )
        doc = await db[COLLECTION].find_one({"_id": existing["_id"]})
        return doc or existing, False

    res = await db[COLLECTION].insert_one(finding)
    finding["_id"] = res.inserted_id
    return finding, True


async def list_findings(
    db: Any,
    org_id: ObjectId,
    *,
    status: str | None = None,
    finding_type: str | None = None,
    severity: str | None = None,
    afm: str | None = None,
    limit: int = 30,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"org_id": org_id}
    if status:
        if status not in STATUSES:
            raise ValueError("invalid status")
        query["status"] = status
    else:
        query["status"] = {"$ne": "closed"}
    if finding_type:
        if finding_type not in FINDING_TYPES:
            raise ValueError("invalid finding type")
        query["type"] = finding_type
    if severity:
        if severity not in SEVERITIES:
            raise ValueError("invalid severity")
        query["severity"] = severity
    if afm:
        query["entities.afm"] = str(afm).strip()

    cursor = (
        db[COLLECTION]
        .find(query)
        .sort([("severity_rank", 1), ("created_at", -1)])
        .limit(max(1, min(100, int(limit))))
    )
    docs = await cursor.to_list(max(1, min(100, int(limit))))
    return [serialize_finding(d) for d in docs]


async def get_finding(
    db: Any, org_id: ObjectId, finding_id: str,
) -> dict[str, Any] | None:
    doc = await db[COLLECTION].find_one({
        "_id": _oid(finding_id),
        "org_id": org_id,
    })
    return serialize_finding(doc)


async def set_status(
    db: Any, org_id: ObjectId, finding_id: str,
    status: str, *, note: str = "",
) -> dict[str, Any] | None:
    if status not in STATUSES:
        raise ValueError("invalid status")
    oid = _oid(finding_id)
    now = now_utc()
    result = await db[COLLECTION].update_one(
        {"_id": oid, "org_id": org_id},
        {"$set": {
            "status": status,
            "status_note": str(note or "")[:1000],
            "status_changed_at": now,
            "updated_at": now,
        }},
    )
    if not result.matched_count:
        return None
    return await get_finding(db, org_id, finding_id)


async def set_feedback(
    db: Any, org_id: ObjectId, finding_id: str,
    *, useful: bool | None = None,
    confirmed: bool | None = None,
    reason: str = "",
    analyst_id: ObjectId | None = None,
) -> dict[str, Any] | None:
    oid = _oid(finding_id)
    now = now_utc()
    result = await db[COLLECTION].update_one(
        {"_id": oid, "org_id": org_id},
        {"$set": {
            "feedback.useful": useful,
            "feedback.confirmed": confirmed,
            "feedback.reason": str(reason or "")[:1000],
            "feedback.analyst_id": analyst_id,
            "feedback.at": now,
            "updated_at": now,
        }},
    )
    if not result.matched_count:
        return None
    return await get_finding(db, org_id, finding_id)


async def summary(db: Any, org_id: ObjectId) -> dict[str, Any]:
    match = {"org_id": org_id, "status": {"$ne": "closed"}}
    rows = await db[COLLECTION].aggregate([
        {"$match": match},
        {"$group": {
            "_id": {"type": "$type", "severity": "$severity"},
            "n": {"$sum": 1},
        }},
    ]).to_list(100)
    by_type: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    total = 0
    for row in rows:
        key = row.get("_id") or {}
        n = int(row.get("n") or 0)
        total += n
        if key.get("type"):
            by_type[key["type"]] = by_type.get(key["type"], 0) + n
        if key.get("severity"):
            by_severity[key["severity"]] = by_severity.get(key["severity"], 0) + n
    return {
        "total": total,
        "by_type": by_type,
        "by_severity": by_severity,
        "statuses": ["new", "triage", "validated", "actioned", "dismissed"],
    }


async def _persist_result(
    db: Any, finding: dict[str, Any], vat: str, *,
    force: bool,
) -> dict[str, Any]:
    doc, created = await upsert_finding(db, finding, force=force)
    if doc.get("status") in ("dismissed", "closed") and not force:
        return {
            "status": "suppressed",
            "afm": vat,
            "id": str(doc.get("_id") or ""),
        }
    return {
        "status": "created" if created else "updated",
        "afm": vat,
        "finding": serialize_finding(doc),
    }


async def run_cash_stress(
    db: Any, org_id: ObjectId, afm: str, *, force: bool = False,
) -> dict[str, Any]:
    inputs = await collect_cash_stress_inputs(db, afm)
    if not inputs:
        return {"status": "not_found", "afm": afm}
    finding = build_cash_stress_finding(
        org_id=org_id,
        vat=inputs["vat"],
        company=inputs["company"],
        edges=inputs["edges"],
        financial=inputs["financial"],
        profile=inputs["profile"],
        incidents=inputs["incidents"],
    )
    if not finding:
        return {
            "status": "no_finding",
            "afm": inputs["vat"],
            "reason": "Δεν συγκεντρώθηκαν αρκετά ανεξάρτητα σήματα.",
        }
    return await _persist_result(
        db, finding, inputs["vat"], force=force)


async def run_conflict_interest(
    db: Any, org_id: ObjectId, afm: str, *, force: bool = False,
) -> dict[str, Any]:
    inputs = await collect_conflict_inputs(db, afm)
    if not inputs:
        return {"status": "not_found", "afm": afm}
    finding = build_conflict_finding(
        org_id=org_id,
        vat=inputs["vat"],
        company=inputs["company"],
        related=inputs["related"],
        related_by_vat=inputs["related_by_vat"],
        edges=inputs["edges"],
        authorities=inputs["authorities"],
    )
    if not finding:
        return {
            "status": "no_finding",
            "afm": inputs["vat"],
            "reason": "Δεν βρέθηκε κοινό πρόσωπο ή σχέση ιδιοκτησίας.",
        }
    return await _persist_result(
        db, finding, inputs["vat"], force=force)


async def run_pre_tender(
    db: Any, org_id: ObjectId, afm: str, *, force: bool = False,
) -> dict[str, Any]:
    inputs = await collect_pre_tender_inputs(db, afm)
    if not inputs:
        return {"status": "not_found", "afm": afm}
    finding = build_pre_tender_from_candidates(
        org_id=org_id,
        vat=inputs["vat"],
        company=inputs["company"],
        candidates=inputs.get("candidates") or [],
    )
    if not finding and inputs.get("projects"):
        finding = build_pre_tender_finding(
            org_id=org_id,
            vat=inputs["vat"],
            company=inputs["company"],
            projects=inputs["projects"],
        )
    if not finding:
        return {
            "status": "no_finding",
            "afm": inputs["vat"],
            "reason": "Δεν βρέθηκε έργο σε προ-διαγωνιστικό στάδιο.",
        }
    return await _persist_result(
        db, finding, inputs["vat"], force=force)


async def run_findings_sweep(
    db: Any, org_id: ObjectId, *, force: bool = False,
) -> dict[str, Any]:
    vats = await subject_vats(db, org_id)
    results: list[dict[str, Any]] = []
    for vat in vats:
        for finding_type, runner in (
            ("cash_stress", run_cash_stress),
            ("conflict_of_interest", run_conflict_interest),
            ("pre_tender", run_pre_tender),
        ):
            result = await runner(db, org_id, vat, force=force)
            if result.get("status") in ("created", "updated"):
                doc = result.get("finding") or {}
                results.append({
                    "type": finding_type,
                    "afm": vat,
                    "id": doc.get("id"),
                    "severity": doc.get("severity"),
                })
    return {
        "subjects": len(vats),
        "findings": len(results),
        "items": results,
    }


async def run_cash_stress_sweep(
    db: Any, org_id: ObjectId, *, force: bool = False,
) -> dict[str, Any]:
    vats = await subject_vats(db, org_id)
    results: list[dict[str, Any]] = []
    for vat in vats:
        result = await run_cash_stress(db, org_id, vat, force=force)
        if result.get("status") in ("created", "updated"):
            results.append({
                "afm": vat,
                "id": (result.get("finding") or {}).get("id"),
                "severity": (result.get("finding") or {}).get("severity"),
            })
    return {
        "subjects": len(vats),
        "findings": len(results),
        "items": results,
    }


__all__ = [
    "COLLECTION",
    "dedup_key",
    "get_finding",
    "list_findings",
    "run_cash_stress",
    "run_cash_stress_sweep",
    "run_conflict_interest",
    "run_findings_sweep",
    "run_pre_tender",
    "set_feedback",
    "set_status",
    "summary",
    "upsert_finding",
]
