"""Catalog product model — a SKU offered by the user's company."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from backend.models.base import MongoModel, PyObjectId, utcnow

IngestionSource = Literal["pdf_upload", "website", "chat", "manual", "gemi"]


class Pricing(BaseModel):
    list_price: float | None = None
    floor_price: float | None = None
    target_price: float | None = None
    last_won_price: float | None = None
    last_won_at: datetime | None = None


class AIGenerationMetadata(BaseModel):
    source: IngestionSource
    source_ref: str | None = None
    extraction_session_id: str | None = None
    model: str | None = None
    generated_at: datetime = Field(default_factory=utcnow)
    user_approved: bool = False
    user_approved_at: datetime | None = None
    user_edits: list[str] = Field(default_factory=list)
    cpv_source: str = ""  # "document" | "inferred" | "user"


class CatalogProduct(MongoModel):
    user_id: PyObjectId

    sku: str
    name: str
    category: str | None = None
    category_original: str | None = None  # η κατηγορία όπως γράφτηκε στο έγγραφο (πριν κανονικοποίηση)
    manufacturer: str | None = None
    description: str = ""
    technical_specs: str = ""
    # Φ2.2 — «προϊόν» ή «υπηρεσία»: ίδιος αγωγός matching, διαφορετικό
    # μήνυμα/φίλτρο. Οι υπηρεσίες επιτρέπουν σε μεγάλες εταιρείες να
    # μπαίνουν σε έργα χωρίς SKU.
    kind: Literal["product", "service"] = "product"

    @field_validator("technical_specs", mode="before")
    @classmethod
    def _coerce_specs(cls, v: Any) -> str:
        if isinstance(v, dict):
            return " ".join(f"{k}: {val}" for k, val in v.items())
        return v or ""

    # AI-generated
    ai_generated_synonyms: list[str] = Field(default_factory=list)
    ai_generated_cpv: list[str] = Field(default_factory=list)
    ai_generated_keywords: list[str] = Field(default_factory=list)
    ai_generation_metadata: AIGenerationMetadata | None = None
    # Ο χρήστης ΕΠΙΒΕΒΑΙΩΣΕ τα προτεινόμενα CPV (tick στον κατάλογο).
    # Πληροφορία εμπιστοσύνης/διαφάνειας — ΔΕΝ αλλάζει τα βάρη matching
    # (η αλήθεια παραμένει το ai_generated_cpv). untick → re-run suggester.
    cpv_confirmed_at: datetime | None = None

    # User overrides
    user_added_synonyms: list[str] = Field(default_factory=list)
    user_excluded_synonyms: list[str] = Field(default_factory=list)
    effective_synonyms: list[str] = Field(default_factory=list)

    packaging: str = ""  # συσκευασία όπως γράφτηκε στο έγγραφο

    pricing: Pricing = Field(default_factory=Pricing)

    knowledge_summary: str = ""
    knowledge_attributes: dict[str, str] = Field(default_factory=dict)
    knowledge_document_ids: list[PyObjectId] = Field(default_factory=list)
    knowledge_evidence_count: int = 0
    knowledge_completeness: float = 0.0
    knowledge_updated_at: datetime | None = None

    active: bool = True
    deleted_at: datetime | None = None
    embedding_id: str | None = None

    def compute_effective_synonyms(self) -> list[str]:
        excluded = {s.lower().strip() for s in self.user_excluded_synonyms}
        seen: dict[str, str] = {}
        for s in (*self.ai_generated_synonyms, *self.user_added_synonyms):
            key = s.lower().strip()
            if key and key not in excluded and key not in seen:
                seen[key] = s.strip()
        return list(seen.values())


class ProductDraft(BaseModel):
    """Lightweight draft used during ingestion review."""

    sku: str
    name: str
    category: str | None = None
    category_original: str | None = None  # όπως γράφτηκε στο έγγραφο (πριν κάθε κανονικοποίηση)
    manufacturer: str | None = None
    description: str = ""
    technical_specs: str = ""
    kind: Literal["product", "service"] = "product"
    ai_generated_synonyms: list[str] = Field(default_factory=list)
    ai_generated_cpv: list[str] = Field(default_factory=list)
    ai_generated_keywords: list[str] = Field(default_factory=list)
    cpv_source: str = ""  # "document" | "inferred" | "" (κανένα)
    packaging: str = ""  # συσκευασία όπως γράφτηκε στο έγγραφο
    price_eur: float | None = None  # τιμή καταλόγου αν αναγράφεται
    confidence: float = 0.0
    needs_review: bool = False
    # Benchmark αγοράς για την παροχή (μέση αξία ανάθεσης) — μόνο για υπηρεσίες
    benchmark: dict | None = None
