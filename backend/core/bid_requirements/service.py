from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime
from typing import Any

from bson import ObjectId

from backend.core.company_knowledge.service import tenant_id_for
from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.bid_requirements import (
    RequirementSource,
    TenderRequirement,
    TenderRequirementVersion,
)

_FINANCIAL = re.compile(
    r"τζ[ιί]ρ|κυκλ\w*\s*εργασι|οικονομικ\w*\s*επ[αά]ρκει|"
    r"ισολογισμ|ιδ[ιί]α\s*κεφ[αά]λαια|τραπεζικ\w*\s*δανει"
)
_LEGAL = re.compile(
    r"αποκλεισμ|ποινικ|δικαστικ|φορολογικ\w*\s*ενημερ|"
    r"ασφαλιστικ\w*\s*ενημερ|καταστατικ|νομιμοποιητ|"
    r"υπευθυνη\s*δηλωση|υπεύθυνη\s*δήλωση"
)
_TECHNICAL = re.compile(
    r"τεχνικ|προδιαγραφ|συστημ|λογισμικ|δικτυ|υποδομ|"
    r"ασφαλ|cloud|data\s*center|sla|υποστηριξ"
)


def _fold(text: str) -> str:
    value = unicodedata.normalize("NFD", text or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", value).lower().strip()


def _fingerprint(text: str, category: str, stage: str, mandatory: bool) -> str:
    raw = "|".join([_fold(text), category, stage, str(mandatory)])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _category_for(text: str) -> str:
    folded = _fold(text)
    if _FINANCIAL.search(folded):
        return "financial_capacity"
    if _LEGAL.search(folded):
        return "contract_term"
    if _TECHNICAL.search(folded):
        return "technical_specification"
    return "other"


def _doc_name(row: Any) -> str:
    if isinstance(row, str):
        return row
    if isinstance(row, dict):
        return str(row.get("name") or row.get("description") or "")
    return str(row or "")


def _candidate(source_key: str, text: str, category: str, stage: str,
               *, mandatory: bool = True, gradable: bool = False,
               required_evidence: list[str] | None = None,
               section: str = "") -> dict[str, Any] | None:
    clean = " ".join(str(text or "").split()).strip()
    if len(clean) < 3:
        return None
    return {
        "source_key": source_key,
        "text": clean,
        "category": category,
        "stage": stage,
        "mandatory": mandatory,
        "gradable": gradable,
        "required_evidence": required_evidence or [],
        "source": RequirementSource(
            kind="tender_analyzer",
            section=section,
            quote=clean[:600],
            source_key=source_key,
        ),
    }


def _candidates(payload: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index, row in enumerate(payload.get("required_documents") or []):
        name = _doc_name(row)
        mandatory = bool(row.get("mandatory", True)) if isinstance(row, dict) else True
        item = _candidate(
            f"analyzer:required_documents:{index}", name,
            "participation_document", "participation",
            mandatory=mandatory, required_evidence=["document"],
            section="required_documents",
        )
        if item:
            out.append(item)
    for index, row in enumerate(payload.get("guarantees") or []):
        kind = str(row.get("kind") or "other")
        text = "Εγγυητική " + kind
        if row.get("percentage") is not None:
            text += " · " + str(row["percentage"]) + "%"
        if row.get("amount_eur") is not None:
            text += " · €" + str(row["amount_eur"])
        item = _candidate(
            f"analyzer:guarantees:{index}", text,
            "guarantee", "participation",
            required_evidence=["guarantee_letter"],
            section="guarantees",
        )
        if item:
            item["criterion"] = "guarantee_" + kind
            item["required_value"] = str(row.get("amount_eur") or row.get("percentage") or "")
            out.append(item)
    for index, row in enumerate(payload.get("killer_clauses") or []):
        text = str(row.get("description") or "")
        item = _candidate(
            f"analyzer:killer_clauses:{index}", text,
            _category_for(text), "participation",
            required_evidence=["document"], section="killer_clauses",
        )
        if item:
            item["criterion"] = "killer_clause"
            item["notes"] = str(row.get("recommendation") or "")
            out.append(item)
    for index, row in enumerate(payload.get("extracted_items") or []):
        if not isinstance(row, dict):
            continue
        specs = str(row.get("technical_specs") or "")
        description = str(row.get("description") or "")
        text = (description + (" — " + specs if specs else "")).strip()
        item = _candidate(
            f"analyzer:extracted_items:{index}", text,
            "technical_specification", "technical",
            required_evidence=["datasheet", "technical_document"],
            section="extracted_items",
        )
        if item:
            item["criterion"] = "technical_specification"
            item["required_value"] = specs[:500]
            out.append(item)
    for key, category, stage in (
        ("delivery_terms", "deliverable", "technical"),
        ("payment_terms", "contract_term", "contract"),
    ):
        value = payload.get(key)
        item = _candidate(
            f"analyzer:{key}:0", str(value or ""),
            category, stage, required_evidence=["contract_term"], section=key,
        )
        if item:
            out.append(item)
    return out


async def _room(db: Any, user: Any, bid_id: str) -> dict[str, Any]:
    try:
        oid = ObjectId(bid_id)
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Invalid bid id") from exc
    room = await db["bid_rooms"].find_one({"_id": oid, "user_id": user.id})
    if not room:
        raise LookupError("Bid room not found")
    return room


async def _serialize(db: Any, doc: dict[str, Any]) -> dict[str, Any]:
    item = TenderRequirement.model_validate(doc)
    return item.model_dump(mode="json")


async def extract_requirements(user: Any, bid_id: str,
                               org: dict[str, Any] | None = None,
                               db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    room = await _room(db, user, bid_id)
    tenant_id = ObjectId(str(room.get("tenant_id") or user.id))
    try:
        tender_id = ObjectId(str(room.get("tender_id")))
    except Exception as exc:  # noqa: BLE001
        raise LookupError("Bid room has no valid tender") from exc
    report = await db["agent_reports"].find_one(
        {
            "tender_id": tender_id,
            "kind": "tender_analyzer",
            "status": "completed",
            "$or": [{"user_id": user.id}, {"user_id": None}],
        },
        sort=[("updated_at", -1)],
    )
    if not report:
        raise LookupError("Tender analyzer report is required before requirements extraction")
    payload = report.get("payload") or {}
    candidates = _candidates(payload)
    existing_rows = await db["tender_requirements"].find(
        {"bid_id": room["_id"], "tenant_id": tenant_id}).to_list(1000)
    existing = {row.get("source_key"): row for row in existing_rows}
    source_keys = {item["source_key"] for item in candidates}
    for item in candidates:
        fingerprint = _fingerprint(
            item["text"], item["category"], item["stage"], item["mandatory"])
        previous = existing.get(item["source_key"])
        if previous:
            if previous.get("fingerprint") == fingerprint:
                continue
            version = int(previous.get("version") or 1)
            snapshot = {key: value for key, value in previous.items() if key != "_id"}
            await db["tender_requirement_versions"].insert_one(
                TenderRequirementVersion(
                    tenant_id=tenant_id,
                    bid_id=room["_id"],
                    requirement_id=previous["_id"],
                    version=version,
                    snapshot=snapshot,
                    changed_by=user.id,
                    reason="analyzer_changed",
                ).to_mongo())
            updated = TenderRequirement(
                tenant_id=tenant_id,
                bid_id=room["_id"],
                tender_id=tender_id,
                created_by=previous.get("created_by") or user.id,
                source_key=item["source_key"],
                category=item["category"],
                stage=item["stage"],
                text=item["text"],
                normalized=_fold(item["text"]),
                mandatory=item["mandatory"],
                gradable=item["gradable"],
                required_evidence=item["required_evidence"],
                criterion=item.get("criterion") or "",
                required_value=item.get("required_value") or "",
                source=item["source"],
                status="draft",
                version=version + 1,
                fingerprint=fingerprint,
                notes=item.get("notes") or "",
            )
            payload_update = updated.to_mongo()
            payload_update.pop("_id", None)
            payload_update.pop("created_at", None)
            payload_update["updated_at"] = utcnow()
            await db["tender_requirements"].update_one(
                {"_id": previous["_id"], "tenant_id": tenant_id},
                {"$set": payload_update})
        else:
            row = TenderRequirement(
                tenant_id=tenant_id,
                bid_id=room["_id"],
                tender_id=tender_id,
                created_by=user.id,
                source_key=item["source_key"],
                category=item["category"],
                stage=item["stage"],
                text=item["text"],
                normalized=_fold(item["text"]),
                mandatory=item["mandatory"],
                gradable=item["gradable"],
                required_evidence=item["required_evidence"],
                criterion=item.get("criterion") or "",
                required_value=item.get("required_value") or "",
                source=item["source"],
                status="draft",
                version=1,
                fingerprint=fingerprint,
                notes=item.get("notes") or "",
            )
            await db["tender_requirements"].insert_one(row.to_mongo())
    for row in existing_rows:
        if row.get("source_key") not in source_keys and row.get("status") != "superseded":
            await db["tender_requirements"].update_one(
                {"_id": row["_id"], "tenant_id": tenant_id},
                {"$set": {"status": "superseded", "updated_at": utcnow()}})
    return await list_requirements(user, bid_id, org=org, db=db)


async def list_requirements(user: Any, bid_id: str,
                            org: dict[str, Any] | None = None,
                            db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    room = await _room(db, user, bid_id)
    tenant_id = ObjectId(str(room.get("tenant_id") or user.id))
    rows = await db["tender_requirements"].find(
        {"bid_id": room["_id"], "tenant_id": tenant_id}
    ).sort([("category", 1), ("stage", 1), ("created_at", 1)]).to_list(1000)
    items = [await _serialize(db, row) for row in rows]
    by_category: dict[str, int] = {}
    by_stage: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for row in rows:
        by_category[row.get("category") or "other"] = by_category.get(row.get("category") or "other", 0) + 1
        by_stage[row.get("stage") or "participation"] = by_stage.get(row.get("stage") or "participation", 0) + 1
        by_status[row.get("status") or "draft"] = by_status.get(row.get("status") or "draft", 0) + 1
    return {
        "bid_id": str(room["_id"]),
        "total": len(items),
        "mandatory": sum(1 for row in rows if row.get("mandatory")),
        "by_category": by_category,
        "by_stage": by_stage,
        "by_status": by_status,
        "requirements": items,
    }
