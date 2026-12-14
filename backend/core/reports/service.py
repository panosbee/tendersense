"""Persistence for org-scoped CPV report categories."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from backend.core.reports.cases import aggregate_category

COLLECTION = "report_profiles"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _slug(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9α-ωά-ώ]+", "-", value)
    return value.strip("-")[:60] or "category"


def _cpvs(values: Any) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        digits = "".join(ch for ch in str(value) if ch.isdigit())[:8]
        if len(digits) < 2 or digits in seen:
            continue
        seen.add(digits)
        out.append(digits)
    return out[:100]


def _keywords(values: Any) -> list[str]:
    if isinstance(values, str):
        values = re.split(r"[,;\n]+", values)
    out: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text = str(value).strip()[:80]
        key = text.casefold()
        if len(text) < 2 or key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out[:100]


def _serialize(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None
    out = {k: v for k, v in doc.items()
           if k not in ("_id", "org_id", "created_by")}
    out["id"] = str(doc.get("_id") or "")
    for key in ("created_at", "updated_at"):
        if isinstance(out.get(key), datetime):
            out[key] = out[key].isoformat()
    return out


async def list_profiles(db: Any, org_id: ObjectId) -> list[dict[str, Any]]:
    rows = await db[COLLECTION].find(
        {"org_id": org_id, "active": {"$ne": False}}
    ).sort("name", 1).to_list(100)
    return [_serialize(row) for row in rows]


async def get_profile(
    db: Any, org_id: ObjectId, profile_id: str,
) -> dict[str, Any] | None:
    if not ObjectId.is_valid(str(profile_id or "")):
        return None
    doc = await db[COLLECTION].find_one({
        "_id": ObjectId(str(profile_id)), "org_id": org_id,
        "active": {"$ne": False},
    })
    return _serialize(doc)


async def create_profile(
    db: Any, org_id: ObjectId, payload: dict[str, Any],
    *, created_by: ObjectId | None = None,
) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()[:120]
    cpvs = _cpvs(payload.get("cpv_prefixes"))
    if not name:
        raise ValueError("Χρειάζεται όνομα κατηγορίας.")
    if not cpvs:
        raise ValueError("Χρειάζεται τουλάχιστον ένα CPV.")
    now = _now()
    slug = _slug(name)
    if await db[COLLECTION].find_one(
            {"org_id": org_id, "slug": slug}):
        slug = f"{slug}-{str(ObjectId())[-6:]}"
    doc = {
        "_id": ObjectId(),
        "org_id": org_id,
        "name": name,
        "slug": slug,
        "cpv_prefixes": cpvs,
        "keywords": _keywords(payload.get("keywords")),
        "min_value_eur": float(payload.get("min_value_eur") or 100000),
        "recent_days": int(payload.get("recent_days") or 30),
        "include_tenders": bool(payload.get("include_tenders", True)),
        "include_ted": bool(payload.get("include_ted", True)),
        "include_calls": bool(payload.get("include_calls", False)),
        "include_deliberations": bool(
            payload.get("include_deliberations", True)),
        "include_expired": bool(payload.get("include_expired", False)),
        "active": True,
        "created_by": created_by,
        "created_at": now,
        "updated_at": now,
    }
    await db[COLLECTION].insert_one(doc)
    return _serialize(doc)


async def update_profile(
    db: Any, org_id: ObjectId, profile_id: str, payload: dict[str, Any],
) -> dict[str, Any] | None:
    if not ObjectId.is_valid(str(profile_id or "")):
        return None
    update: dict[str, Any] = {"updated_at": _now()}
    if "name" in payload:
        name = str(payload.get("name") or "").strip()[:120]
        if not name:
            raise ValueError("Χρειάζεται όνομα κατηγορίας.")
        update["name"] = name
        update["slug"] = _slug(name)
    if "cpv_prefixes" in payload:
        cpvs = _cpvs(payload.get("cpv_prefixes"))
        if not cpvs:
            raise ValueError("Χρειάζεται τουλάχιστον ένα CPV.")
        update["cpv_prefixes"] = cpvs
    if "keywords" in payload:
        update["keywords"] = _keywords(payload.get("keywords"))
    if "min_value_eur" in payload:
        update["min_value_eur"] = float(
            payload.get("min_value_eur") or 100000)
    if "recent_days" in payload:
        update["recent_days"] = int(payload.get("recent_days") or 30)
    for key in ("include_tenders", "include_ted", "include_calls",
                "include_deliberations", "include_expired", "active"):
        if key in payload:
            update[key] = bool(payload[key])
    result = await db[COLLECTION].update_one(
        {"_id": ObjectId(str(profile_id)), "org_id": org_id},
        {"$set": update},
    )
    if not result.matched_count:
        return None
    return await get_profile(db, org_id, profile_id)


async def delete_profile(
    db: Any, org_id: ObjectId, profile_id: str,
) -> bool:
    if not ObjectId.is_valid(str(profile_id or "")):
        return False
    result = await db[COLLECTION].delete_one({
        "_id": ObjectId(str(profile_id)), "org_id": org_id,
    })
    return bool(result.deleted_count)


async def preview(
    db: Any, org_id: ObjectId, profile_id: str,
) -> dict[str, Any] | None:
    if not ObjectId.is_valid(str(profile_id or "")):
        return None
    doc = await db[COLLECTION].find_one({
        "_id": ObjectId(str(profile_id)), "org_id": org_id,
        "active": {"$ne": False},
    })
    if not doc:
        return None
    return await aggregate_category(db, doc)


__all__ = [
    "COLLECTION",
    "create_profile",
    "delete_profile",
    "get_profile",
    "list_profiles",
    "preview",
    "update_profile",
]
