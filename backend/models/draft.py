"""Draft proposal model — AI-generated bid drafts for matched tenders."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.models.base import MongoModel, PyObjectId, utcnow


DraftStatus = Literal["draft", "edited", "approved", "submitted", "discarded"]


class DraftSection(BaseModel):
    """One titled section of the proposal (compliance sheet, pricing, etc.)."""
    key: str
    title: str
    content: str  # Markdown
    auto_generated: bool = True


class PriceSuggestion(BaseModel):
    suggested_price_eur: float
    rationale: str
    historical_low_eur: float | None = None
    historical_high_eur: float | None = None
    historical_count: int = 0
    floor_price_eur: float | None = None  # from product.pricing.floor_price


class ChecklistItem(BaseModel):
    label: str
    required: bool = True
    done: bool = False
    notes: str = ""


class Draft(MongoModel):
    model_config = ConfigDict(
        arbitrary_types_allowed=True,
        populate_by_name=True,
        protected_namespaces=(),
    )

    user_id: PyObjectId
    match_id: PyObjectId
    tender_id: PyObjectId
    product_id: PyObjectId

    # Snapshots
    tender_source: str
    tender_source_id: str
    tender_title: str
    tender_authority_name: str
    tender_deadline: datetime | None = None
    product_sku: str
    product_name: str

    # AI-generated content
    summary: str = ""               # Short executive summary of the tender
    sections: list[DraftSection] = Field(default_factory=list)
    price: PriceSuggestion | None = None
    checklist: list[ChecklistItem] = Field(default_factory=list)

    # User overrides
    user_edited_content: dict[str, str] = Field(default_factory=dict)  # section_key → markdown
    user_price_eur: float | None = None
    user_notes: str = ""

    status: DraftStatus = "draft"
    submitted_at: datetime | None = None

    # Cost telemetry
    model_used: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_eur: float = 0.0
    generated_at: datetime = Field(default_factory=utcnow)
