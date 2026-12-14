"""Product Knowledge Base API — document evidence vault for catalog products."""
from __future__ import annotations

import asyncio
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.core.files.validation import UploadRejected, validate_upload
from backend.core.product_knowledge.service import (
    create_documents,
    get_document,
    knowledge_stats,
    link_document,
    list_documents,
    process_document,
    serialize_document,
)
from backend.db.mongo import get_db
from backend.deps import current_org, require_supplier as get_current_user
from backend.models.product_knowledge import ProductKnowledgeLinkRequest
from backend.models.user import User

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])


@router.post("/panoptis")
async def upload_panoptis_files(
    files: list[UploadFile] = File(..., description="PDF/DOCX/XLSX αρχεία ΠΑΝΟΠΤΗ"),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Ανέβασμα εσωτερικών αρχείων ΠΑΝΟΠΤΗ στην KB (searchable)."""
    from backend.core.knowledge.panoptis import upload_panoptis

    payload: list[tuple[str, bytes]] = []
    for uploaded in files:
        payload.append((uploaded.filename or "document", await uploaded.read()))
    return await upload_panoptis(user.id, payload)


@router.get("/panoptis/search")
async def search_panoptis_files(
    q: str = Query(..., min_length=2, max_length=500),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Σημασιολογική αναζήτηση στα αρχεία ΠΑΝΟΠΤΗ (E5 embeddings)."""
    from backend.core.knowledge.panoptis import search_panoptis

    return await search_panoptis(user.id, q)


class PanoptisAskIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    k: int = Field(default=6, ge=1, le=12)


@router.post("/panoptis/ask")
async def ask_panoptis_files(
    payload: PanoptisAskIn,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """RAG απάντηση από τα έγγραφα του χρήστη, με citations [n]."""
    from backend.core.knowledge.qa import ask_panoptis

    return await ask_panoptis(user.id, payload.question, k=payload.k)


@router.post("/documents")
async def upload_knowledge_documents(
    files: list[UploadFile] = File(..., description="One or more product PDF files"),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    if not files:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "At least one PDF required")

    settings = get_settings()
    payload: list[tuple[str, bytes]] = []
    for uploaded in files:
        filename = uploaded.filename or "document.pdf"
        if not filename.lower().endswith(".pdf"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Not a PDF: {filename}")
        data = await uploaded.read()
        if len(data) > settings.ingestion_max_file_mb * 1024 * 1024:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                f"{filename} exceeds {settings.ingestion_max_file_mb}MB",
            )
        try:
            validate_upload(filename, data)
        except UploadRejected as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        payload.append((filename, data))

    try:
        documents = await create_documents(
            ObjectId(str(user.id)), payload,
            tenant_id=ObjectId(str(org["_id"])) if org else ObjectId(str(user.id)))
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    async def _runner(document_ids: list[ObjectId]) -> None:
        from loguru import logger

        # Παράλληλα με όριο 2 — ένα αργό έγγραφο δεν μπλοκάρει τα υπόλοιπα.
        sem = asyncio.Semaphore(2)

        async def _one(document_id: ObjectId) -> None:
            async with sem:
                try:
                    await process_document(document_id)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("Knowledge document background processing failed {}: {}", document_id, exc)

        await asyncio.gather(*[_one(did) for did in document_ids])

    document_ids = [doc.id for doc in documents if doc.id]
    if document_ids:
        asyncio.create_task(_runner(document_ids))
    return {"documents": [serialize_document(doc) for doc in documents]}


@router.get("/documents")
async def list_knowledge_documents(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    documents = await list_documents(ObjectId(str(user.id)), status=status_filter, limit=limit)
    return {"documents": documents, "total": len(documents)}


@router.get("/documents/{document_id}")
async def get_knowledge_document(
    document_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    document = await get_document(ObjectId(str(user.id)), document_id)
    if not document:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Knowledge document not found")
    return document


@router.patch("/documents/{document_id}/link")
async def link_knowledge_document(
    document_id: str,
    payload: ProductKnowledgeLinkRequest,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        document = await link_document(ObjectId(str(user.id)), document_id, payload.sku.strip())
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return serialize_document(document)


@router.patch("/documents/{document_id}/company-wide")
async def company_wide_document(
    document_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Σημειώνει έγγραφο ως ΕΤΑΙΡΙΚΟ (ISO/πιστοποιητικά/πολιτικές) —
    ισχύει για όλα τα SKU και τροφοδοτεί το Compliance Matrix."""
    from backend.core.product_knowledge.service import mark_company_wide

    try:
        document = await mark_company_wide(ObjectId(str(user.id)), document_id)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return serialize_document(document)


@router.post("/documents/{document_id}/reprocess")
async def reprocess_knowledge_document(
    document_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    existing = await get_document(ObjectId(str(user.id)), document_id)
    if not existing:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Knowledge document not found")
    if existing.get("status") in {"uploaded", "extracting", "analyzing", "matching"}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Document is already processing")

    async def _runner() -> None:
        from loguru import logger

        try:
            await process_document(ObjectId(document_id))
        except Exception as exc:  # noqa: BLE001
            logger.exception("Knowledge document reprocess failed {}: {}", document_id, exc)

    asyncio.create_task(_runner())
    return {"status": "queued", "document_id": document_id}


@router.get("/products")
async def list_products_with_knowledge(
    user: User = Depends(get_current_user),
    active_only: bool = Query(default=True),
    limit: int = Query(default=2000, ge=1, le=5000),
) -> dict[str, Any]:
    query: dict[str, Any] = {"user_id": user.id}
    if active_only:
        query["active"] = True
    query["deleted_at"] = None
    cursor = get_db().catalogs.find(query).sort("updated_at", -1).limit(limit)
    products: list[dict[str, Any]] = []
    company_wide_docs = await get_db()["product_knowledge_documents"].count_documents(
        {"user_id": user.id, "company_wide": True, "status": "linked"})
    async for product in cursor:
        products.append({
            "id": str(product.get("_id")),
            "sku": product.get("sku"),
            "name": product.get("name"),
            "manufacturer": product.get("manufacturer"),
            "category": product.get("category"),
            "knowledge_summary": product.get("knowledge_summary") or "",
            "knowledge_completeness": product.get("knowledge_completeness") or 0.0,
            "knowledge_evidence_count": product.get("knowledge_evidence_count") or 0,
            "knowledge_document_count": len(product.get("knowledge_document_ids") or []),
            "company_wide_documents": company_wide_docs,
            "knowledge_updated_at": product.get("knowledge_updated_at").isoformat() if product.get("knowledge_updated_at") else None,
        })
    return {"products": products, "total": len(products), "company_wide_documents": company_wide_docs}


@router.get("/stats")
async def get_knowledge_stats(user: User = Depends(get_current_user)) -> dict[str, Any]:
    return await knowledge_stats(ObjectId(str(user.id)))
