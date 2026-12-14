from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from bson import ObjectId

from backend.core.company_bi.vat_flow import resolve_user_vat
from backend.db.mongo import get_db
from backend.models.company_knowledge import (
    CompanyCertification,
    CompanyDocument,
    CompanyEntity,
    CompanyFinancialCapability,
    CompanyKnowledgeFolder,
    CompanyPartnership,
    CompanyPersonnel,
    CompanyProject,
    CompanyTechnicalCapability,
    DocumentSubjectRef,
    EvidenceRef,
    EvidenceStatus,
    FolderCounts,
    VerificationStatus,
)
from backend.models.base import utcnow

COLLECTIONS = (
    "company_entities",
    "company_documents",
    "company_certifications",
    "company_projects",
    "company_project_evidence",
    "company_personnel",
    "company_partnerships",
    "company_financial_capabilities",
    "company_technical_capabilities",
)


def tenant_id_for(user: Any, org: dict[str, Any] | None = None) -> ObjectId:
    if org and org.get("_id") is not None:
        return ObjectId(str(org["_id"]))
    value = getattr(user, "org_id", None) or getattr(user, "id", None)
    if value is None:
        raise ValueError("tenant scope requires user.id or org._id")
    return ObjectId(str(value))


def _as_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            return datetime.strptime(text[:len(fmt) + 2], fmt).date()
        except ValueError:
            continue
    return None


def _status_for_expiry(expires: Any) -> str:
    parsed = _as_date(expires)
    if parsed and parsed < datetime.now(timezone.utc).date():
        return "expired"
    return "active"


def _document_status(value: str | None) -> EvidenceStatus:
    if value == "linked" or value == "review":
        return "reviewed"
    if value in {"extracting", "analyzing", "matching"}:
        return "processing"
    if value == "failed":
        return "rejected"
    return "uploaded"


def _document_type(value: str | None) -> str:
    allowed = {
        "legal", "certificate", "declaration", "insurance", "guarantee",
        "financial", "reference", "methodology", "policy", "sla",
        "datasheet", "manual", "brochure", "price_list", "other",
    }
    return value if value in allowed else "other"


async def _upsert(db: Any, collection: str, query: dict[str, Any],
                  model: Any) -> None:
    payload = model.to_mongo()
    payload.pop("_id", None)
    payload.pop("created_at", None)
    payload["updated_at"] = utcnow()
    await db[collection].update_one(
        query,
        {"$set": payload, "$setOnInsert": {"created_at": utcnow()}},
        upsert=True,
    )


async def _load_entity(db: Any, tenant_id: ObjectId, user: Any) -> dict[str, Any]:
    vat = await resolve_user_vat(db, user)
    card = await db["company_cards"].find_one({"afm": vat}) if vat else None
    profile = await db["supplier_profile"].find_one({"user_id": user.id}) or {}
    gemi = (card or {}).get("gemi") or {}
    legal_name = (
        (card or {}).get("name")
        or profile.get("company_name")
        or getattr(user, "company_name", None)
        or "Company"
    )
    entity = CompanyEntity(
        tenant_id=tenant_id,
        created_by=user.id,
        legal_name=str(legal_name),
        vat_number=str(vat or ""),
        gemi_number=str(gemi.get("ar_gemi") or ""),
        legal_form=str(gemi.get("legal_type") or ""),
        group_parent=str(profile.get("group_parent") or ""),
        source="company_card" if card else "declared",
        verification_status="needs_review" if card else "declared",
    )
    query = {"tenant_id": tenant_id}
    if entity.vat_number:
        query["vat_number"] = entity.vat_number
    else:
        query["legal_name"] = entity.legal_name
    await _upsert(db, "company_entities", query, entity)
    return await db["company_entities"].find_one(query)


async def _sync_capabilities(db: Any, user: Any, tenant_id: ObjectId,
                             entity_id: ObjectId, caps: dict[str, Any]) -> None:
    for index, service in enumerate(caps.get("services") or []):
        title = str(service.get("title") or "").strip()
        if not title:
            continue
        cap = CompanyTechnicalCapability(
            tenant_id=tenant_id,
            entity_id=entity_id,
            created_by=user.id,
            title=title,
            description=str(service.get("description") or ""),
            cpv_codes=[str(c) for c in service.get("cpv_codes") or []],
            keywords=[str(k) for k in service.get("keywords") or []],
            source_ref=f"company_capabilities:service:{index}",
        )
        await _upsert(
            db, "company_technical_capabilities",
            {"tenant_id": tenant_id, "source_ref": cap.source_ref}, cap)

    for index, cert in enumerate(caps.get("certifications") or []):
        name = str(cert.get("name") or "").strip()
        if not name:
            continue
        row = CompanyCertification(
            tenant_id=tenant_id,
            entity_id=entity_id,
            created_by=user.id,
            name=name,
            issuer=str(cert.get("issuer") or ""),
            valid_until=_as_date(cert.get("expires")),
            status=_status_for_expiry(cert.get("expires")),
            source_ref=f"company_capabilities:cert:{index}",
        )
        await _upsert(
            db, "company_certifications",
            {"tenant_id": tenant_id, "source_ref": row.source_ref}, row)

    for index, project in enumerate(caps.get("references") or []):
        title = str(project.get("title") or "").strip()
        if not title:
            continue
        year = project.get("year")
        start = date(int(year), 1, 1) if str(year or "").isdigit() else None
        row = CompanyProject(
            tenant_id=tenant_id,
            entity_ids=[entity_id],
            created_by=user.id,
            title=title,
            client_name=str(project.get("authority") or ""),
            authority_name=str(project.get("authority") or ""),
            value_eur=project.get("value_eur"),
            start_date=start,
            status="completed" if start else "unknown",
            summary=str(project.get("summary") or ""),
            source_ref=f"company_capabilities:reference:{index}",
        )
        await _upsert(
            db, "company_projects",
            {"tenant_id": tenant_id, "source_ref": row.source_ref}, row)

    for index, partner in enumerate(caps.get("partners") or []):
        name = str(partner.get("name") or "").strip()
        if not name:
            continue
        row = CompanyPartnership(
            tenant_id=tenant_id,
            entity_id=entity_id,
            partner_name=name,
            partner_vat=str(partner.get("vat") or ""),
            relationship_type="partner",
            scope=str(partner.get("capabilities") or ""),
            source_ref=f"company_capabilities:partner:{index}",
        )
        await _upsert(
            db, "company_partnerships",
            {"tenant_id": tenant_id, "source_ref": row.source_ref}, row)


async def _sync_knowledge(db: Any, user: Any, tenant_id: ObjectId,
                          entity_id: ObjectId) -> None:
    cursor = db["product_knowledge_documents"].find(
        {"$or": [{"tenant_id": tenant_id}, {"user_id": user.id}]},
        {
            "filename": 1, "sha256": 1, "size_bytes": 1, "storage_path": 1,
            "status": 1, "page_count": 1, "used_ocr": 1, "document_type": 1,
            "raw_text_chars": 1, "extraction_warnings": 1,
            "company_wide": 1, "matched_sku": 1, "reviewed_by_user": 1,
            "certifications": 1, "updated_at": 1,
        },
    ).sort("updated_at", -1).limit(500)
    docs = await cursor.to_list(500)
    for doc in docs:
        linked = bool(doc.get("company_wide") or doc.get("matched_sku"))
        if not linked and doc.get("status") == "failed":
            continue
        scope = "company" if doc.get("company_wide") else (
            "product" if doc.get("matched_sku") else "company")
        subject_refs: list[DocumentSubjectRef] = [
            DocumentSubjectRef(subject_type="entity", subject_id=str(entity_id))]
        if doc.get("matched_sku"):
            subject_refs.append(DocumentSubjectRef(
                subject_type="product", subject_id=str(doc["matched_sku"])))
        row = CompanyDocument(
            tenant_id=tenant_id,
            entity_id=entity_id,
            created_by=user.id,
            scope=scope,
            document_type=_document_type(doc.get("document_type")),
            title=str(doc.get("filename") or ""),
            filename=str(doc.get("filename") or ""),
            mime_type="application/pdf" if str(doc.get("filename") or "").lower().endswith(".pdf") else "",
            sha256=str(doc.get("sha256") or ""),
            size_bytes=int(doc.get("size_bytes") or 0),
            storage_path=str(doc.get("storage_path") or ""),
            page_count=doc.get("page_count"),
            raw_text_chars=int(doc.get("raw_text_chars") or 0),
            extraction_warnings=[str(x) for x in (doc.get("extraction_warnings") or [])],
            used_ocr=bool(doc.get("used_ocr")),
            parser="product_knowledge_documents",
            parser_version="v1",
            status=_document_status(doc.get("status")),
            verification_status="verified" if doc.get("reviewed_by_user") else "needs_review",
            subject_refs=subject_refs,
            legacy_source="product_knowledge_documents",
            legacy_id=str(doc.get("_id") or ""),
        )
        await _upsert(
            db, "company_documents",
            {"tenant_id": tenant_id,
             "legacy_source": "product_knowledge_documents",
             "legacy_id": row.legacy_id}, row)
        saved = await db["company_documents"].find_one({
            "tenant_id": tenant_id,
            "legacy_source": "product_knowledge_documents",
            "legacy_id": row.legacy_id,
        })
        if saved:
            await db["product_knowledge_documents"].update_one(
                {"_id": doc["_id"]},
                {"$set": {"canonical_document_id": saved["_id"]}},
            )
        if doc.get("document_type") == "certificate":
            if saved:
                names = [
                    str(cert.get("value") or cert.get("key") or "")
                    for cert in (doc.get("certifications") or [])
                    if cert.get("value") or cert.get("key")
                ]
                cert_row = CompanyCertification(
                    tenant_id=tenant_id,
                    entity_id=entity_id,
                    created_by=user.id,
                    name=(names[0] if names else Path(row.filename).stem),
                    issuer="",
                    status="active",
                    verification_status="needs_review",
                    evidence_refs=[EvidenceRef(
                        document_id=saved["_id"], quote=row.filename, page_number=1)],
                    source_ref=f"knowledge:cert:{row.legacy_id}",
                )
                await _upsert(
                    db, "company_certifications",
                    {"tenant_id": tenant_id, "source_ref": cert_row.source_ref}, cert_row)


async def sync_company_folder(user: Any, org: dict[str, Any] | None = None,
                              db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    entity = await _load_entity(db, tenant_id, user)
    entity_id = ObjectId(str(entity["_id"]))
    caps = await db["company_capabilities"].find_one({"user_id": user.id}) or {}
    await _sync_capabilities(db, user, tenant_id, entity_id, caps)
    await _sync_knowledge(db, user, tenant_id, entity_id)
    return await folder_summary(user, org=org, db=db)


async def folder_summary(user: Any, org: dict[str, Any] | None = None,
                         db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    entity = await db["company_entities"].find_one({"tenant_id": tenant_id})
    counts = FolderCounts(
        entities=await db["company_entities"].count_documents({"tenant_id": tenant_id}),
        documents=await db["company_documents"].count_documents({"tenant_id": tenant_id}),
        certifications=await db["company_certifications"].count_documents({"tenant_id": tenant_id}),
        projects=await db["company_projects"].count_documents({"tenant_id": tenant_id}),
        project_evidence=await db["company_project_evidence"].count_documents({"tenant_id": tenant_id}),
        personnel=await db["company_personnel"].count_documents({"tenant_id": tenant_id}),
        partnerships=await db["company_partnerships"].count_documents({"tenant_id": tenant_id}),
        financial_capabilities=await db["company_financial_capabilities"].count_documents({"tenant_id": tenant_id}),
        technical_capabilities=await db["company_technical_capabilities"].count_documents({"tenant_id": tenant_id}),
    )
    verified = await db["company_documents"].count_documents(
        {"tenant_id": tenant_id, "verification_status": "verified"})
    review = await db["company_documents"].count_documents(
        {"tenant_id": tenant_id,
         "verification_status": {"$in": ["declared", "needs_review"]}})
    folder = CompanyKnowledgeFolder(
        tenant_id=tenant_id,
        entity=CompanyEntity.model_validate(entity) if entity else None,
        counts=counts,
        verified_documents=verified,
        documents_needing_review=review,
        last_sync_at=utcnow(),
    )
    return folder.model_dump(mode="json")


def _jsonable(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


async def folder_detail(user: Any, org: dict[str, Any] | None = None,
                        db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    entity = await db["company_entities"].find_one({"tenant_id": tenant_id})
    async def rows(name: str, limit: int = 200) -> list[dict[str, Any]]:
        return await db[name].find({"tenant_id": tenant_id}).limit(limit).to_list(limit)
    return _jsonable({
        "tenant_id": str(tenant_id),
        "entity": entity,
        "documents": await rows("company_documents"),
        "certifications": await rows("company_certifications"),
        "projects": await rows("company_projects"),
        "project_evidence": await rows("company_project_evidence"),
        "personnel": await rows("company_personnel"),
        "partnerships": await rows("company_partnerships"),
        "financial_capabilities": await rows("company_financial_capabilities"),
        "technical_capabilities": await rows("company_technical_capabilities"),
    })


async def _insert_model(db: Any, collection: str, model: Any) -> dict[str, Any]:
    payload = model.to_mongo()
    payload.pop("_id", None)
    result = await db[collection].insert_one(payload)
    doc = await db[collection].find_one({"_id": result.inserted_id})
    return doc or payload


async def create_project(user: Any, data: dict[str, Any],
                         org: dict[str, Any] | None = None,
                         db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    entity = await _load_entity(db, tenant_id, user)
    row = CompanyProject(
        tenant_id=tenant_id,
        entity_ids=[entity["_id"]],
        created_by=user.id,
        title=str(data.get("title") or "").strip(),
        client_name=str(data.get("client_name") or ""),
        authority_name=str(data.get("authority_name") or data.get("client_name") or ""),
        role=str(data.get("role") or ""),
        value_eur=data.get("value_eur"),
        start_date=_as_date(data.get("start_date")),
        end_date=_as_date(data.get("end_date")),
        status=data.get("status") or "unknown",
        technologies=[str(x) for x in data.get("technologies") or []],
        cpv_codes=[str(x) for x in data.get("cpv_codes") or []],
        summary=str(data.get("summary") or ""),
        source_ref="manual:project:" + uuid4().hex,
    )
    if not row.title:
        raise ValueError("Project title required")
    return _jsonable(await _insert_model(db, "company_projects", row))


async def create_personnel(user: Any, data: dict[str, Any],
                           org: dict[str, Any] | None = None,
                           db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    entity = await _load_entity(db, tenant_id, user)
    row = CompanyPersonnel(
        tenant_id=tenant_id,
        entity_id=entity["_id"],
        created_by=user.id,
        full_name=str(data.get("full_name") or "").strip(),
        role=str(data.get("role") or ""),
        seniority=str(data.get("seniority") or ""),
        employment_type=str(data.get("employment_type") or ""),
        availability=data.get("availability") or "unknown",
        skills=[str(x) for x in data.get("skills") or []],
        certifications=[str(x) for x in data.get("certifications") or []],
        experience_years=data.get("experience_years"),
        source_ref="manual:personnel:" + uuid4().hex,
    )
    if not row.full_name:
        raise ValueError("Full name required")
    return _jsonable(await _insert_model(db, "company_personnel", row))


async def create_financial(user: Any, data: dict[str, Any],
                           org: dict[str, Any] | None = None,
                           db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    entity = await _load_entity(db, tenant_id, user)
    try:
        year = int(data.get("fiscal_year"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Fiscal year required") from exc
    row = CompanyFinancialCapability(
        tenant_id=tenant_id,
        entity_id=entity["_id"],
        created_by=user.id,
        fiscal_year=year,
        revenue_eur=data.get("revenue_eur"),
        equity_eur=data.get("equity_eur"),
        financial_ratio=data.get("financial_ratio"),
        source_ref=f"manual:financial:{year}",
    )
    return _jsonable(await _insert_model(db, "company_financial_capabilities", row))


async def create_partnership(user: Any, data: dict[str, Any],
                             org: dict[str, Any] | None = None,
                             db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    entity = await _load_entity(db, tenant_id, user)
    row = CompanyPartnership(
        tenant_id=tenant_id,
        entity_id=entity["_id"],
        created_by=user.id,
        partner_name=str(data.get("partner_name") or "").strip(),
        partner_vat=str(data.get("partner_vat") or ""),
        relationship_type=str(data.get("relationship_type") or "partner"),
        status=data.get("status") or "unknown",
        scope=str(data.get("scope") or ""),
        cpv_codes=[str(x) for x in data.get("cpv_codes") or []],
        declaration_required=bool(data.get("declaration_required")),
        valid_until=_as_date(data.get("valid_until")),
        source_ref="manual:partner:" + uuid4().hex,
    )
    if not row.partner_name:
        raise ValueError("Partner name required")
    return _jsonable(await _insert_model(db, "company_partnerships", row))


async def update_entity(user: Any, data: dict[str, Any],
                        org: dict[str, Any] | None = None,
                        db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    allowed = {
        "legal_name", "vat_number", "gemi_number", "legal_form",
        "group_parent", "confidentiality", "verification_status",
    }
    fields = {k: v for k, v in data.items() if k in allowed and v is not None}
    if not fields:
        raise ValueError("No editable entity fields")
    fields["updated_at"] = utcnow()
    await db["company_entities"].update_one({"tenant_id": tenant_id}, {"$set": fields})
    return _jsonable(await db["company_entities"].find_one({"tenant_id": tenant_id}))


async def link_evidence(user: Any, data: dict[str, Any],
                        org: dict[str, Any] | None = None,
                        db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    try:
        subject_id = ObjectId(str(data.get("subject_id")))
        document_id = ObjectId(str(data.get("document_id")))
    except Exception as exc:  # noqa: BLE001
        raise ValueError("Invalid id") from exc
    subject_type = str(data.get("subject_type") or "")
    collections = {
        "project": "company_projects",
        "personnel": "company_personnel",
        "certification": "company_certifications",
        "financial": "company_financial_capabilities",
        "technical": "company_technical_capabilities",
    }
    if subject_type not in collections:
        raise ValueError("Unsupported subject_type")
    subject = await db[collections[subject_type]].find_one(
        {"_id": subject_id, "tenant_id": tenant_id})
    document = await db["company_documents"].find_one(
        {"_id": document_id, "tenant_id": tenant_id})
    if not subject or not document:
        raise LookupError("Evidence subject or document not found")
    ref = {
        "document_id": document_id,
        "page_number": int(data["page_number"]) if data.get("page_number") is not None else None,
        "quote": str(data.get("quote") or "")[:2000],
    }
    if subject_type == "project":
        from backend.models.company_knowledge import CompanyProjectEvidence

        evidence = CompanyProjectEvidence(
            tenant_id=tenant_id,
            project_id=subject_id,
            created_by=user.id,
            evidence_type=data.get("evidence_type") or "other",
            document_id=document_id,
            evidence_ref=ref,
            source_ref="manual:project-evidence:" + uuid4().hex,
        )
        created = await _insert_model(db, "company_project_evidence", evidence)
        await db["company_projects"].update_one(
            {"_id": subject_id, "tenant_id": tenant_id},
            {"$set": {"verification_status": "needs_review", "updated_at": utcnow()}})
        return _jsonable(created)
    fields: dict[str, Any] = {"updated_at": utcnow()}
    if subject_type == "personnel" and data.get("evidence_type") == "cv":
        fields["cv_document_id"] = document_id
    if subject_type == "financial":
        fields["source_document_id"] = document_id
    await db[collections[subject_type]].update_one(
        {"_id": subject_id, "tenant_id": tenant_id},
        {"$set": fields, "$push": {"evidence_refs": ref}})
    return _jsonable(await db[collections[subject_type]].find_one(
        {"_id": subject_id, "tenant_id": tenant_id}))


ITEM_COLLECTIONS = {
    "document": "company_documents",
    "project": "company_projects",
    "personnel": "company_personnel",
    "certification": "company_certifications",
    "financial": "company_financial_capabilities",
    "technical": "company_technical_capabilities",
    "partnership": "company_partnerships",
}


async def set_item_verification(user: Any, item_type: str, item_id: str,
                                status: str,
                                org: dict[str, Any] | None = None,
                                db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    collection = ITEM_COLLECTIONS.get(item_type)
    if not collection:
        raise ValueError("Unsupported item type")
    if status not in ("verified", "rejected", "needs_review"):
        raise ValueError("Unsupported verification status")
    try:
        oid = ObjectId(str(item_id))
    except Exception as exc:  # noqa: BLE001
        raise ValueError("Invalid item id") from exc
    tenant_id = tenant_id_for(user, org)
    fields: dict[str, Any] = {
        "verification_status": status,
        "updated_at": utcnow(),
    }
    if status == "verified":
        fields["approved_by"] = user.id
    result = await db[collection].update_one(
        {"_id": oid, "tenant_id": tenant_id}, {"$set": fields})
    if not result.matched_count:
        raise LookupError("Item not found")
    row = await db[collection].find_one({"_id": oid, "tenant_id": tenant_id})
    return _jsonable(row)
