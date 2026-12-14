"""Constants and serialization helpers for intel findings."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from bson import ObjectId

COLLECTION = "intel_findings"

FINDING_TYPES = ("cash_stress", "conflict_of_interest", "pre_tender")
STATUSES = ("new", "triage", "validated", "actioned", "dismissed", "closed")
SEVERITIES = ("info", "low", "medium", "high", "critical")
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

DEFAULT_FEEDBACK = {
    "useful": None,
    "confirmed": None,
    "reason": "",
    "analyst_id": None,
    "at": None,
}

DEFAULT_OUTCOME = {
    "status": None,
    "value_eur": None,
    "at": None,
}


def now_utc() -> datetime:
    return datetime.now(UTC)


def stable_hash(*parts: Any) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(str(part or "").encode("utf-8", "ignore"))
        h.update(b"\0")
    return h.hexdigest()


def dedup_key(finding_type: str, entity_key: str) -> str:
    return f"{finding_type}:{entity_key}"


def severity_rank(severity: str) -> int:
    return SEVERITY_RANK.get(severity, 9)


def _as_iso(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat()
    if isinstance(value, ObjectId):
        return str(value)
    return value


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime | ObjectId):
        return _as_iso(value)
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def serialize_finding(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None
    out = {k: _jsonable(v) for k, v in doc.items() if k != "_id"}
    out["id"] = str(doc["_id"]) if doc.get("_id") is not None else None
    return out


def validate_finding(doc: dict[str, Any]) -> None:
    if doc.get("type") not in FINDING_TYPES:
        raise ValueError("invalid finding type")
    if doc.get("severity") not in SEVERITIES:
        raise ValueError("invalid finding severity")
    if not doc.get("dedup_key"):
        raise ValueError("missing dedup_key")
    if not doc.get("org_id"):
        raise ValueError("missing org_id")
    if not doc.get("title"):
        raise ValueError("missing title")
    if not doc.get("evidence"):
        raise ValueError("missing evidence")
