"""Company Capabilities API — Φ2.1/Φ2.2/Φ2.4. Supplier-only.

- GET/PUT  /api/capabilities             → προφίλ ικανοτήτων (services,
  certifications, references, partners)
- POST     /api/capabilities/services/{i}/to-catalog → κάνει μια υπηρεσία
  matchable entry στον κατάλογο (kind=service) — μπαίνει στο AI matching
- GET      /api/capabilities/partner-suggestions → πιθανοί εταίροι για
  κοινοπραξία, από το δίκτυο αναδόχων ΚΗΜΔΗΣ (consortium v0)
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.deps import current_org, require_supplier
from backend.core.agent.tenants import TenantError, assert_bid_permission_for_org
from backend.models.base import utcnow
from backend.models.capabilities import (
    Certification,
    CapabilityService,
    Partner,
    ReferenceProject,
)
from backend.models.user import User

router = APIRouter(prefix="/api/capabilities", tags=["capabilities"])

COLLECTION = "company_capabilities"


class CapabilitiesPayload(BaseModel):
    services: list[CapabilityService] = Field(default_factory=list, max_length=60)
    certifications: list[Certification] = Field(default_factory=list, max_length=60)
    references: list[ReferenceProject] = Field(default_factory=list, max_length=40)
    partners: list[Partner] = Field(default_factory=list, max_length=40)


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _clean(doc: dict[str, Any] | None) -> dict[str, Any]:
    if not doc:
        return {
            "services": [],
            "certifications": [],
            "references": [],
            "partners": [],
            "updated_at": None,
        }
    return {
        "services": doc.get("services") or [],
        "certifications": doc.get("certifications") or [],
        "references": doc.get("references") or [],
        "partners": doc.get("partners") or [],
        "updated_at": _iso(doc.get("updated_at")),
    }


@router.get("")
async def get_capabilities(user: User = Depends(require_supplier)) -> dict[str, Any]:
    db = get_db()
    doc = await db[COLLECTION].find_one({"user_id": user.id})
    data = _clean(doc)

    # Αμφίδρομη σύνδεση: ΑΦΜ/ανακάλυψη + γνώση + κατάλογος.
    from backend.core.company_bi.vat_flow import resolve_user_vat

    vat = await resolve_user_vat(db, user)
    card = await db["company_cards"].find_one({"afm": vat}) if vat else None
    kb_certs: list[dict[str, Any]] = []
    async for kb in db["product_knowledge_documents"].find(
            {"user_id": user.id, "status": "linked"},
            {"filename": 1, "certifications": 1, "company_wide": 1}):
        for cert in (kb.get("certifications") or [])[:20]:
            kb_certs.append({
                "key": cert.get("key"), "value": cert.get("value"),
                "filename": kb.get("filename"),
                "company_wide": bool(kb.get("company_wide")),
            })
    catalog_items = [
        {"sku": p.get("sku"), "name": p.get("name"),
         "product_kind": p.get("product_kind")}
        async for p in db["catalogs"].find(
            {"user_id": user.id, "active": True, "deleted_at": None},
            {"sku": 1, "name": 1, "product_kind": 1}).limit(200)
    ]
    folder_certifications = [
        {
            "id": str(cert.get("_id") or ""),
            "name": cert.get("name"),
            "issuer": cert.get("issuer"),
            "status": cert.get("status"),
            "verification_status": cert.get("verification_status"),
            "valid_until": _iso(cert.get("valid_until")),
        }
        async for cert in db["company_certifications"].find(
            {"tenant_id": user.id}).sort("updated_at", -1).limit(60)
    ]
    return {
        **data,
        "vat_number": vat,
        "has_discovery": bool(card),
        "knowledge_certifications": kb_certs[:60],
        "folder_certifications": folder_certifications,
        "catalog_items": catalog_items,
        "has_catalog": bool(catalog_items),
    }


@router.get("/folder")
async def get_company_knowledge_folder(
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import folder_summary

    return await folder_summary(user, org=org)


@router.patch("/folder/{item_type}/{item_id}/verify")
async def verify_folder_item(
    item_type: str,
    item_id: str,
    payload: dict[str, Any],
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import set_item_verification
    try:
        await assert_bid_permission_for_org(user, org, "review")
    except TenantError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    try:
        return await set_item_verification(
            user, item_type, item_id, str(payload.get("status") or "verified"),
            org=org)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/folder/documents", status_code=201)
async def upload_company_folder_documents(
    files: list[UploadFile] = File(...),
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.archive import upload_company_documents

    try:
        return await upload_company_documents(user, files, org=org)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/folder/detail")
async def get_company_knowledge_folder_detail(
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import folder_detail

    return await folder_detail(user, org=org)


@router.patch("/folder/entity")
async def patch_company_entity(
    payload: dict[str, Any],
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import update_entity

    try:
        return await update_entity(user, payload, org=org)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/folder/projects", status_code=201)
async def create_company_project(
    payload: dict[str, Any],
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import create_project

    try:
        return await create_project(user, payload, org=org)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/folder/personnel", status_code=201)
async def create_company_personnel(
    payload: dict[str, Any],
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import create_personnel

    try:
        return await create_personnel(user, payload, org=org)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/folder/financial", status_code=201)
async def create_company_financial(
    payload: dict[str, Any],
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import create_financial

    try:
        return await create_financial(user, payload, org=org)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/folder/partnerships", status_code=201)
async def create_company_partnership(
    payload: dict[str, Any],
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import create_partnership

    try:
        return await create_partnership(user, payload, org=org)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/folder/evidence", status_code=201)
async def link_company_evidence(
    payload: dict[str, Any],
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import link_evidence

    try:
        return await link_evidence(user, payload, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/folder/sync")
async def sync_company_knowledge_folder(
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.company_knowledge.service import sync_company_folder

    return await sync_company_folder(user, org=org)


@router.put("")
async def put_capabilities(
    payload: CapabilitiesPayload,
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    db = get_db()
    now = utcnow()
    await db[COLLECTION].update_one(
        {"user_id": user.id},
        {"$set": {
            "services": [s.model_dump() for s in payload.services],
            "certifications": [c.model_dump() for c in payload.certifications],
            "references": [r.model_dump() for r in payload.references],
            "partners": [p.model_dump() for p in payload.partners],
            "updated_at": now,
        }, "$setOnInsert": {"user_id": user.id, "created_at": now}},
        upsert=True,
    )
    doc = await db[COLLECTION].find_one({"user_id": user.id})
    return _clean(doc)


def _digits_prefixes(values: list[str], *, min_len: int = 4) -> set[str]:
    out: set[str] = set()
    for raw in values:
        digits = "".join(ch for ch in (raw or "") if ch.isdigit())
        if len(digits) >= min_len:
            out.add(digits[:6] if len(digits) >= 6 else digits)
    return out


async def _suggestion_prefixes(user: User, cpv: str | None) -> set[str]:
    prefixes: set[str] = set()
    if cpv:
        prefixes |= _digits_prefixes(re.split(r"[,\s;]+", cpv))
    if prefixes:
        return prefixes
    db = get_db()
    async for product in db.catalogs.find(
        {"user_id": user.id, "deleted_at": None}, {"ai_generated_cpv": 1}
    ):
        prefixes |= _digits_prefixes(product.get("ai_generated_cpv") or [])
    caps = await db[COLLECTION].find_one({"user_id": user.id})
    for service in (caps or {}).get("services") or []:
        prefixes |= _digits_prefixes(service.get("cpv_codes") or [])
    return prefixes


@router.get("/partner-suggestions")
async def partner_suggestions(
    cpv: str | None = Query(default=None, max_length=300),
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    """Προτεινόμενοι εταίροι κοινοπραξίας από δημόσια δεδομένα ΚΗΜΔΗΣ.

    Επιλέγει αναδόχους που έχουν δουλέψει σε ίδιες CPV οικογένειες με τις
    δικές μας ικανότητες/κατάλογο — για κάλυψη κενών σε μεγάλα έργα.
    """
    db = get_db()
    prefixes = sorted(await _suggestion_prefixes(user, cpv))[:20]
    if not prefixes:
        return {"items": [], "cpv_prefixes": [], "note": "Δεν βρέθηκαν CPV — πρόσθεσε υπηρεσίες ή CPV."}
    excluded_names: set[str] = set()
    profile = await db["supplier_profile"].find_one({"user_id": user.id}, {"company_name": 1})
    if profile and profile.get("company_name"):
        excluded_names.add(profile["company_name"].lower())
    items: list[dict[str, Any]] = []
    cursor = db["competitors"].find({"top_cpvs": {"$in": prefixes}}).sort("contract_count", -1).limit(12)
    async for doc in cursor:
        name = doc.get("name") or ""
        if name.lower() in excluded_names:
            continue
        items.append({
            "name": name,
            "vat": doc.get("vat_number"),
            "contract_count": doc.get("contract_count"),
            "total_cost_eur": doc.get("total_cost_eur"),
            "top_cpvs": (doc.get("top_cpvs") or [])[:6],
            "last_signed": _iso(doc.get("last_signed")),
        })
        if len(items) >= 8:
            break

    # Fallback: CPV-aware graph (COMPANY_CPV) όταν το competitors corpus
    # είναι κενό/λίγο — χρησιμοποιεί τις πραγματικές αναθέσεις.
    if len(items) < 4:
        from backend.core.company_bi.vat_flow import normalize_vat

        own_vat = normalize_vat(getattr(user, "vat_number", None)) or ""
        divisions = sorted({p[:2] for p in prefixes if len(p) >= 2})
        if divisions:
            edges = await db["tender_graph_edges"].find(
                {"relation": "COMPANY_CPV",
                 "dst_key": {"$in": divisions}},
                {"_id": 0, "src_key": 1, "n_contracts": 1,
                 "total_eur": 1},
            ).sort("n_contracts", -1).limit(30).to_list(30)
            vats = [e["src_key"] for e in edges
                    if e.get("src_key") and e["src_key"] != own_vat]
            companies = {
                c["vat"]: c async for c in db["market_companies"].find(
                    {"vat": {"$in": vats}},
                    {"_id": 0, "vat": 1, "name": 1, "n_contracts": 1,
                     "cpv2": 1})
            }
            seen = {str(i.get("vat")) for i in items}
            for edge in edges:
                vat_key = str(edge.get("src_key") or "")
                if not vat_key or vat_key == own_vat or vat_key in seen:
                    continue
                company = companies.get(vat_key)
                if not company:
                    continue
                items.append({
                    "name": company.get("name"),
                    "vat": vat_key,
                    "contract_count": edge.get("n_contracts"),
                    "total_cost_eur": edge.get("total_eur"),
                    "top_cpvs": divisions[:6],
                    "last_signed": None,
                    "source": "graph",
                })
                seen.add(vat_key)
                if len(items) >= 8:
                    break
    return {"items": items, "cpv_prefixes": prefixes}


@router.get("/qualification")
async def qualification(
    tender_id: str = Query(..., min_length=8, max_length=40),
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    """Φ2.3 — έλεγχος προϋποθέσεων διαγωνισμού vs προφίλ ικανοτήτων.

    Ντετερμινιστικός: πιστοποιητικά-τύπου απαιτήσεις (ISO/GDPR/CE…) από την
    ανάλυση του Analyzer, αντιπαραβαλλόμενες με τα δηλωμένα πιστοποιητικά.
    """
    from bson import ObjectId

    if not ObjectId.is_valid(tender_id):
        raise HTTPException(status_code=400, detail="Άκυρο tender_id.")
    db = get_db()
    caps = await db[COLLECTION].find_one({"user_id": user.id}) or {}
    tid = ObjectId(tender_id)
    reports = await (
        db["agent_reports"].find({
            "tender_id": tid,
            "kind": "tender_analyzer",
            "status": "completed",
            "$or": [{"user_id": user.id}, {"user_id": None}],
        })
        .sort("updated_at", -1)
        .limit(1)
        .to_list(1)
    )
    if not reports:
        raise HTTPException(
            status_code=404,
            detail="Δεν υπάρχει ολοκληρωμένη ανάλυση (Analyzer) — τρέξε «Ανάλυση» στον διαγωνισμό.",
        )
    from backend.core.qualification import build_qualification_check

    result = build_qualification_check(
        certifications=caps.get("certifications") or [],
        services=caps.get("services") or [],
        references=caps.get("references") or [],
        analyzer_payload=reports[0].get("payload") or {},
    )
    tender = await db["tenders"].find_one({"_id": tid}, {"title": 1, "authority_name": 1})
    result["tender"] = {
        "id": tender_id,
        "title": (tender or {}).get("title"),
        "authority": (tender or {}).get("authority_name"),
    }
    return result


@router.post("/services/{index}/to-catalog", status_code=201)
async def service_to_catalog(
    index: int,
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    """Δημιουργεί matchable entry (kind=service) από μια υπηρεσία ικανοτήτων."""
    from backend.models.catalog import AIGenerationMetadata, CatalogProduct

    db = get_db()
    doc = await db[COLLECTION].find_one({"user_id": user.id})
    services = (doc or {}).get("services") or []
    if index < 0 or index >= len(services):
        raise HTTPException(status_code=404, detail="Η υπηρεσία δεν υπάρχει.")
    service = services[index]
    title = (service.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Η υπηρεσία δεν έχει τίτλο.")

    existing = await db.catalogs.find_one(
        {"user_id": user.id, "kind": "service", "name": title, "deleted_at": None},
        {"_id": 1, "sku": 1},
    )
    if existing:
        return {"created": False, "already_exists": True, "id": str(existing["_id"]), "sku": existing.get("sku")}

    base = "SVC-" + (re.sub(r"[^A-Z0-9]", "", title.upper())[:10] or "SERVICE")
    sku = base
    for counter in range(1, 60):
        clash = await db.catalogs.find_one({"user_id": user.id, "sku": sku}, {"_id": 1})
        if not clash:
            break
        sku = f"{base}-{counter}"

    product = CatalogProduct(
        user_id=user.id,
        sku=sku,
        name=title,
        category="Υπηρεσίες",
        description=service.get("description") or "",
        ai_generated_cpv=[c.strip() for c in (service.get("cpv_codes") or []) if c.strip()][:8],
        ai_generated_keywords=[k.strip() for k in (service.get("keywords") or []) if k.strip()][:30],
        kind="service",
        cpv_confirmed_at=utcnow() if service.get("cpv_codes") else None,
        ai_generation_metadata=AIGenerationMetadata(source="manual", cpv_source="user"),
        active=True,
    )
    res = await db.catalogs.insert_one(product.to_mongo())
    product.id = res.inserted_id
    try:
        from backend.core.embeddings.catalog_indexer import index_products

        await index_products(str(user.id), [product])
    except Exception:  # noqa: BLE001
        from loguru import logger

        logger.warning("capabilities: indexing service {} failed", sku)
    return {"created": True, "id": str(res.inserted_id), "sku": sku}
