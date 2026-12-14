from __future__ import annotations

from typing import Any

from bson import ObjectId

from backend.models.base import utcnow
from backend.models.company_knowledge import (
    CompanyDocument,
    DocumentPage,
    DocumentSubjectRef,
)

COLLECTION = "company_documents"


def _legacy_status(value: str | None) -> str:
    if value in {"linked", "review"}:
        return "reviewed"
    if value in {"extracting", "analyzing", "matching"}:
        return "processing"
    if value == "failed":
        return "rejected"
    return "uploaded"


async def ensure_canonical_for_legacy(db: Any, legacy: Any) -> ObjectId | None:
    data = legacy if isinstance(legacy, dict) else legacy.model_dump()
    legacy_id = str(data.get("_id") or data.get("id") or "")
    user_id = data.get("user_id")
    if not legacy_id or not user_id:
        return None
    tenant_id = ObjectId(str(data.get("tenant_id") or user_id))
    existing = await db[COLLECTION].find_one({
        "tenant_id": tenant_id,
        "legacy_source": "product_knowledge_documents",
        "legacy_id": legacy_id,
    })
    if existing:
        await db["product_knowledge_documents"].update_one(
            {"_id": ObjectId(legacy_id)},
            {"$set": {"canonical_document_id": existing["_id"]}},
        )
        return existing["_id"]
    entity = await db["company_entities"].find_one({"tenant_id": tenant_id})
    entity_id = entity.get("_id") if entity else None
    document = CompanyDocument(
        tenant_id=tenant_id,
        entity_id=entity_id,
        created_by=user_id,
        scope="company",
        document_type=data.get("document_type") or "other",
        title=str(data.get("filename") or ""),
        filename=str(data.get("filename") or ""),
        mime_type="application/pdf",
        sha256=str(data.get("sha256") or ""),
        size_bytes=int(data.get("size_bytes") or 0),
        storage_path=str(data.get("storage_path") or ""),
        page_count=data.get("page_count"),
        used_ocr=bool(data.get("used_ocr")),
        parser="product_knowledge_documents",
        parser_version="v1",
        status=_legacy_status(data.get("status")),
        verification_status="needs_review",
        subject_refs=[DocumentSubjectRef(
            subject_type="entity", subject_id=str(entity_id))] if entity_id else [],
        legacy_source="product_knowledge_documents",
        legacy_id=legacy_id,
    )
    payload = document.to_mongo()
    payload.pop("_id", None)
    payload["created_at"] = utcnow()
    payload["updated_at"] = utcnow()
    result = await db[COLLECTION].insert_one(payload)
    await db["product_knowledge_documents"].update_one(
        {"_id": ObjectId(legacy_id)},
        {"$set": {"canonical_document_id": result.inserted_id}},
    )
    return result.inserted_id


async def update_canonical_from_legacy(db: Any, legacy: Any,
                                       extraction: Any | None = None) -> None:
    data = legacy if isinstance(legacy, dict) else legacy.model_dump()
    canonical_id = data.get("canonical_document_id")
    if not canonical_id:
        canonical_id = await ensure_canonical_for_legacy(db, legacy)
    if not canonical_id:
        return
    pages = []
    if extraction is not None:
        for page in getattr(extraction, "pages", []) or []:
            pages.append(DocumentPage(
                page_number=page.page_number,
                text=str(page.text or "")[:6000],
                text_chars=page.char_count,
                used_ocr=getattr(page, "extractor", "") == "tesseract",
            ))
    fields: dict[str, Any] = {
        "updated_at": utcnow(),
        "status": _legacy_status(data.get("status")),
        "used_ocr": bool(getattr(extraction, "used_ocr", data.get("used_ocr"))),
        "page_count": getattr(extraction, "page_count", data.get("page_count")),
        "raw_text_chars": getattr(extraction, "char_count", len(getattr(extraction, "text", "") or "")),
        "document_type": data.get("document_type") or "other",
    }
    if pages:
        fields["pages"] = [page.model_dump() for page in pages]
    subject_refs = []
    entity_id = data.get("entity_id")
    if entity_id:
        subject_refs.append({"subject_type": "entity", "subject_id": str(entity_id), "role": ""})
    if data.get("matched_sku"):
        fields["scope"] = "product"
        subject_refs.append({"subject_type": "product", "subject_id": str(data["matched_sku"]), "role": ""})
    else:
        fields["scope"] = "company"
    if subject_refs:
        fields["subject_refs"] = subject_refs
    await db[COLLECTION].update_one({"_id": canonical_id}, {"$set": fields})
