from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId, utcnow

EvidenceStatus = Literal[
    "uploaded", "processing", "reviewed", "approved", "expired",
    "superseded", "rejected",
]
VerificationStatus = Literal["declared", "needs_review", "verified", "rejected"]
Confidentiality = Literal["public", "internal", "restricted", "confidential"]
DocumentScope = Literal[
    "company", "product", "project", "person", "partner",
    "certification", "financial", "tender", "other",
]
DocumentType = Literal[
    "legal", "certificate", "declaration", "insurance", "guarantee",
    "financial", "reference", "methodology", "policy", "sla",
    "datasheet", "manual", "brochure", "price_list", "other",
]
ProjectStatus = Literal["planned", "in_progress", "completed", "cancelled", "unknown"]
PersonnelAvailability = Literal["available", "limited", "unavailable", "unknown"]
PartnershipStatus = Literal["active", "expired", "draft", "terminated", "unknown"]
CapabilityStatus = Literal["active", "draft", "expired", "retired"]


class CompanyAddress(BaseModel):
    street: str = ""
    city: str = ""
    postal_code: str = ""
    country: str = "GR"


class CompanyRepresentative(BaseModel):
    full_name: str
    role: str = ""
    document_id: PyObjectId | None = None


class CompanyEntity(MongoModel):
    tenant_id: PyObjectId
    created_by: PyObjectId | None = None
    legal_name: str
    vat_number: str = ""
    gemi_number: str = ""
    legal_form: str = ""
    status: str = "active"
    addresses: list[CompanyAddress] = Field(default_factory=list)
    representatives: list[CompanyRepresentative] = Field(default_factory=list)
    group_parent: str = ""
    source: str = "declared"
    verification_status: VerificationStatus = "declared"
    confidentiality: Confidentiality = "internal"
    approved_by: PyObjectId | None = None


class EvidenceRef(BaseModel):
    document_id: PyObjectId
    page_number: int | None = None
    block_id: str | None = None
    section_path: list[str] = Field(default_factory=list)
    table_id: str | None = None
    row: int | None = None
    column: int | None = None
    quote: str = ""
    quote_sha256: str | None = None
    bbox: list[float] | None = None


class DocumentSubjectRef(BaseModel):
    subject_type: Literal[
        "entity", "product", "project", "person", "partner",
        "certification", "financial", "other",
    ]
    subject_id: str
    role: str = ""


class DocumentPage(BaseModel):
    page_number: int
    text: str = ""
    text_chars: int = 0
    used_ocr: bool = False
    ocr_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class CompanyDocument(MongoModel):
    tenant_id: PyObjectId
    entity_id: PyObjectId | None = None
    created_by: PyObjectId | None = None
    scope: DocumentScope = "company"
    document_type: DocumentType = "other"
    title: str = ""
    filename: str
    mime_type: str = ""
    sha256: str
    size_bytes: int = 0
    storage_path: str
    page_count: int | None = None
    pages: list[DocumentPage] = Field(default_factory=list)
    raw_text_chars: int = 0
    extraction_warnings: list[str] = Field(default_factory=list)
    used_ocr: bool = False
    parser: str = "unknown"
    parser_version: str = ""
    status: EvidenceStatus = "uploaded"
    verification_status: VerificationStatus = "declared"
    confidentiality: Confidentiality = "internal"
    valid_from: date | None = None
    valid_until: date | None = None
    approved_by: PyObjectId | None = None
    subject_refs: list[DocumentSubjectRef] = Field(default_factory=list)
    legacy_source: str = ""
    legacy_id: str = ""


class CompanyCertification(MongoModel):
    tenant_id: PyObjectId
    entity_id: PyObjectId
    created_by: PyObjectId | None = None
    name: str
    standard: str = ""
    issuer: str = ""
    certificate_number: str = ""
    scope: str = ""
    valid_from: date | None = None
    valid_until: date | None = None
    status: CapabilityStatus = "active"
    verification_status: VerificationStatus = "declared"
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    owner_user_id: PyObjectId | None = None
    source_ref: str = ""


class CompanyProject(MongoModel):
    tenant_id: PyObjectId
    entity_ids: list[PyObjectId] = Field(default_factory=list)
    created_by: PyObjectId | None = None
    title: str
    client_name: str = ""
    authority_name: str = ""
    role: str = ""
    participation_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    value_eur: float | None = Field(default=None, ge=0)
    currency: str = "EUR"
    start_date: date | None = None
    end_date: date | None = None
    status: ProjectStatus = "unknown"
    technologies: list[str] = Field(default_factory=list)
    cpv_codes: list[str] = Field(default_factory=list)
    summary: str = ""
    confidentiality: Confidentiality = "internal"
    verification_status: VerificationStatus = "declared"
    source_ref: str = ""


class CompanyProjectEvidence(MongoModel):
    tenant_id: PyObjectId
    project_id: PyObjectId
    created_by: PyObjectId | None = None
    evidence_type: Literal[
        "contract", "completion_certificate", "acceptance",
        "reference_letter", "other",
    ] = "other"
    document_id: PyObjectId
    evidence_ref: EvidenceRef | None = None
    issuer: str = ""
    issued_at: date | None = None
    valid_until: date | None = None
    verification_status: VerificationStatus = "needs_review"
    approved_by: PyObjectId | None = None
    source_ref: str = ""


class CompanyPersonnel(MongoModel):
    tenant_id: PyObjectId
    entity_id: PyObjectId | None = None
    partner_id: PyObjectId | None = None
    created_by: PyObjectId | None = None
    full_name: str
    role: str = ""
    seniority: str = ""
    employment_type: str = ""
    availability: PersonnelAvailability = "unknown"
    availability_note: str = ""
    skills: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    experience_years: float | None = Field(default=None, ge=0)
    cv_document_id: PyObjectId | None = None
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    consent_status: str = "unknown"
    verification_status: VerificationStatus = "declared"
    source_ref: str = ""


class CompanyPartnership(MongoModel):
    tenant_id: PyObjectId
    entity_id: PyObjectId
    partner_name: str
    partner_vat: str = ""
    partner_entity_id: PyObjectId | None = None
    created_by: PyObjectId | None = None
    relationship_type: str = ""
    status: PartnershipStatus = "unknown"
    scope: str = ""
    cpv_codes: list[str] = Field(default_factory=list)
    product_refs: list[str] = Field(default_factory=list)
    agreement_document_id: PyObjectId | None = None
    declaration_required: bool = False
    valid_until: date | None = None
    verification_status: VerificationStatus = "declared"
    source_ref: str = ""


class CompanyFinancialCapability(MongoModel):
    tenant_id: PyObjectId
    entity_id: PyObjectId
    created_by: PyObjectId | None = None
    fiscal_year: int
    revenue_eur: float | None = Field(default=None, ge=0)
    equity_eur: float | None = None
    financial_ratio: float | None = None
    source_document_id: PyObjectId | None = None
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    verification_status: VerificationStatus = "declared"
    approved_by: PyObjectId | None = None
    source_ref: str = ""


class CompanyTechnicalCapability(MongoModel):
    tenant_id: PyObjectId
    entity_id: PyObjectId
    created_by: PyObjectId | None = None
    title: str
    description: str = ""
    cpv_codes: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    delivery_capacity: str = ""
    status: CapabilityStatus = "active"
    verification_status: VerificationStatus = "declared"
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    source_ref: str = ""


class FolderCounts(BaseModel):
    entities: int = 0
    documents: int = 0
    certifications: int = 0
    projects: int = 0
    project_evidence: int = 0
    personnel: int = 0
    partnerships: int = 0
    financial_capabilities: int = 0
    technical_capabilities: int = 0


class CompanyKnowledgeFolder(BaseModel):
    tenant_id: PyObjectId | None = None
    entity: CompanyEntity | None = None
    counts: FolderCounts = Field(default_factory=FolderCounts)
    verified_documents: int = 0
    documents_needing_review: int = 0
    last_sync_at: Any = None
