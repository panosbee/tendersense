from __future__ import annotations

import re
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from backend.config import get_settings
from backend.core.company_knowledge.service import (
    _insert_model,
    _jsonable,
    _load_entity,
    tenant_id_for,
)
from backend.core.files.validation import validate_upload
from backend.core.ingestion.pdf_extractor import extract_pdf_text
from backend.core.knowledge.panoptis import extract_text as extract_office_text
from backend.db.mongo import get_db
from backend.models.company_knowledge import (
    CompanyCertification,
    CompanyDocument,
    DocumentPage,
    DocumentSubjectRef,
    EvidenceRef,
)
from backend.utils.hashing import save_bytes_sharded

SUPPORTED = {".pdf", ".docx", ".xlsx", ".xml"}
DOC_TYPES = (
    ("guarantee", ("εγγυητ", "εγγύηση", "guarantee", "bond")),
    ("insurance", ("ασφαλιστ", "insurance")),
    ("financial", ("ισολογισμ", "φορολογικ", "οικονομικ", "τζιρ", "financial")),
    ("reference", ("βεβαιωσ", "εμπειρ", "reference", "συστατ")),
    ("methodology", ("μεθοδολογ", "methodology")),
    ("legal", ("καταστατικ", "νομιμοποιητ", "legal", "εκπροσωπηση", "γενικο πιστοποιητικο")),
    ("policy", ("πολιτικ", "policy", "gdpr")),
    ("sla", ("sla", "service level")),
    ("declaration", ("δηλωσ", "declaration")),
    ("certificate", ("πιστοποιητ", "certificate", "iso", "ce mark", "διαπιστευτ")),
    ("datasheet", ("datasheet", "τεχνικο φυλλαδιο", "τεχνικά χαρακτηριστικά")),
    ("manual", ("manual", "εγχειριδι")),
)
MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xml": "application/xml",
}


def _fold(text: str) -> str:
    value = unicodedata.normalize("NFD", text or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", value).lower().strip()


def classify_document(filename: str, text: str) -> str:
    haystack = _fold(Path(filename or "").stem + " " + (text or "")[:4000])
    for kind, needles in DOC_TYPES:
        if any(needle in haystack for needle in needles):
            return kind
    return "other"


def _extract_xml(data: bytes) -> str:
    root = ET.fromstring(data)
    parts: list[str] = []
    for element in root.iter():
        text = (element.text or "").strip()
        if text:
            parts.append(f"{element.tag}: {text}")
        tail = (element.tail or "").strip()
        if tail:
            parts.append(tail)
    return "\n".join(parts)


def _extract(filename: str, data: bytes) -> tuple[str, list[DocumentPage], int, bool, list[str]]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        result = extract_pdf_text(data, max_pages=get_settings().ingestion_max_pages)
        pages = [
            DocumentPage(
                page_number=page.page_number,
                text=page.text[:6000],
                text_chars=page.char_count,
                used_ocr=page.extractor == "tesseract",
            )
            for page in result.pages[:120]
        ]
        return result.text, pages, result.page_count, result.used_ocr, result.warnings
    text = extract_office_text(filename, data) if suffix in {".docx", ".xlsx"} else _extract_xml(data)
    trimmed = text[:6000]
    pages = [DocumentPage(page_number=1, text=trimmed, text_chars=len(text))]
    return text, pages, 1 if text else 0, False, []


async def upload_company_documents(user: Any, files: list[UploadFile],
                                   org: dict[str, Any] | None = None,
                                   db: Any | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    tenant_id = tenant_id_for(user, org)
    entity = await _load_entity(db, tenant_id, user)
    entity_id = entity["_id"]
    settings = get_settings()
    documents: list[dict[str, Any]] = []
    certifications: list[dict[str, Any]] = []
    for uploaded in files:
        filename = uploaded.filename or "document"
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED:
            raise ValueError(f"Μη υποστηριζόμενος τύπος: {filename}")
        data = await uploaded.read()
        if len(data) > settings.ingestion_max_file_mb * 1024 * 1024:
            raise ValueError(f"Το {filename} υπερβαίνει το όριο μεγέθους.")
        validate_upload(filename, data)
        digest, path = save_bytes_sharded(
            settings.upload_dir / "company_evidence", data, ext=suffix)
        existing = await db["company_documents"].find_one(
            {"tenant_id": tenant_id, "sha256": digest})
        if existing:
            documents.append(existing)
            continue
        text, pages, page_count, used_ocr, warnings = _extract(filename, data)
        doc_type = classify_document(filename, text)
        row = CompanyDocument(
            tenant_id=tenant_id,
            entity_id=entity_id,
            created_by=user.id,
            scope="company",
            document_type=doc_type,
            title=Path(filename).stem,
            filename=filename,
            mime_type=MIME.get(suffix, ""),
            sha256=digest,
            size_bytes=len(data),
            storage_path=str(path),
            page_count=page_count,
            pages=pages,
            raw_text_chars=len(text),
            extraction_warnings=warnings,
            used_ocr=used_ocr,
            parser="company_archive",
            parser_version="v1",
            status="uploaded",
            verification_status="needs_review",
            subject_refs=[DocumentSubjectRef(
                subject_type="entity", subject_id=str(entity_id))],
            legacy_source="company_archive",
            legacy_id="",
        )
        saved = await _insert_model(db, "company_documents", row)
        raw_id = saved.get("_id")
        row.legacy_id = str(raw_id or "")
        await db["company_documents"].update_one(
            {"_id": raw_id}, {"$set": {"legacy_id": row.legacy_id}})
        saved["_id"] = str(raw_id or "")
        saved["legacy_id"] = row.legacy_id
        documents.append(saved)
        if doc_type == "certificate":
            cert = CompanyCertification(
                tenant_id=tenant_id,
                entity_id=entity_id,
                created_by=user.id,
                name=Path(filename).stem,
                issuer="",
                scope="",
                status="active",
                verification_status="needs_review",
                evidence_refs=[EvidenceRef(
                    document_id=raw_id, quote=filename, page_number=1)],
                source_ref=f"company_archive:cert:{saved['_id']}",
            )
            certifications.append(
                await _insert_model(db, "company_certifications", cert))
    return _jsonable({
        "documents": documents,
        "certifications": certifications,
        "count": len(documents),
    })
