"""Product Knowledge Base models — product documents, facts and evidence."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId


KnowledgeDocumentStatus = Literal[
    "uploaded", "extracting", "analyzing", "matching", "review", "linked", "failed"
]
KnowledgeDocumentType = Literal[
    "datasheet", "certificate", "declaration", "manual", "brochure", "price_list",
    # Enterprise/μεγάλες διακηρύξεις: ό,τι ζητά ο φάκελος προσφοράς.
    # Η αλυσίδα OCR→AI ταξινομεί ΚΑΙ αυτά, ώστε το compliance να λέει
    # «λείπει το Χ» και να το συνδέει όταν ανέβει.
    "insurance",      # ασφαλιστήρια (αστική ευθύνη, προσωπικού κ.λπ.)
    "guarantee",      # εγγυητικές συμμετοχής/καλής εκτέλεσης
    "financial",      # ισολογισμοί/οικονομικές καταστάσεις/φορολογικά
    "reference",      # βεβαιώσεις εμπειρίας/έργα αναφοράς/συστάσεις
    "methodology",    # μεθοδολογία/τεχνική προσέγγιση υπηρεσίας
    "legal",          # καταστατικό/νομιμοποιητικά/εκπροσώπηση
    "policy",         # πολιτικές (GDPR, ασφάλεια πληροφοριών κ.λπ.)
    "sla",            # συμφωνητικά επιπέδου υπηρεσίας
    "other",
]


class KnowledgeEvidence(BaseModel):
    page_number: int | None = None
    quote: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class ProductKnowledgeFact(BaseModel):
    key: str
    value: str
    category: str = "technical"
    unit: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence: list[KnowledgeEvidence] = Field(default_factory=list)


class ProductKnowledgeDocument(MongoModel):
    user_id: PyObjectId
    tenant_id: PyObjectId | None = None
    canonical_document_id: PyObjectId | None = None

    filename: str
    sha256: str
    size_bytes: int
    storage_path: str

    status: KnowledgeDocumentStatus = "uploaded"
    progress_message: str | None = None
    error_message: str | None = None

    page_count: int | None = None
    raw_text_chars: int = 0
    used_ocr: bool = False
    extraction_warnings: list[str] = Field(default_factory=list)

    document_type: KnowledgeDocumentType | None = None
    summary_gr: str = ""
    extracted_product_names: list[str] = Field(default_factory=list)
    extracted_skus: list[str] = Field(default_factory=list)
    extracted_manufacturer: str | None = None
    facts: list[ProductKnowledgeFact] = Field(default_factory=list)
    certifications: list[ProductKnowledgeFact] = Field(default_factory=list)

    matched_product_id: PyObjectId | None = None
    matched_sku: str | None = None
    matched_product_name: str | None = None
    match_confidence: float = 0.0
    match_reason: str = ""
    match_signals: dict[str, Any] = Field(default_factory=dict)

    # Πολυπροϊοντικά έγγραφα: συνδέονται με Ν προϊόντα μέσω document_chunks
    # (ΟΧΙ με ένα argmax SKU — αλλιώς τα facts όλων των προϊόντων μολύνουν
    # το evidence ενός).
    multi_product: bool = False
    linked_skus: list[str] = Field(default_factory=list)

    # Εταιρικό έγγραφο (ISO/πιστοποιητικά/πολιτικές): ισχύει για ΟΛΑ τα SKU —
    # όχι για ένα προϊόν. Το evidence του μετράει στο Compliance Matrix
    # για κάθε match.
    company_wide: bool = False

    linked_at: datetime | None = None
    reviewed_by_user: bool = False
    reviewed_at: datetime | None = None


class ProductKnowledgeUploadResponse(BaseModel):
    documents: list[ProductKnowledgeDocument]


class ProductKnowledgeLinkRequest(BaseModel):
    sku: str
