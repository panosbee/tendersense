from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId

RequirementCategory = Literal[
    "participation_document", "technical_capacity", "financial_capacity",
    "technical_specification", "methodology", "staffing", "timeline",
    "guarantee", "deliverable", "contract_term", "other",
]
RequirementStage = Literal["participation", "technical", "financial", "contract", "award"]
RequirementStatus = Literal["draft", "reviewed", "approved", "superseded"]


class RequirementSource(BaseModel):
    kind: str = "tender_analyzer"
    document_id: PyObjectId | None = None
    page_number: int | None = None
    section: str = ""
    table: str = ""
    row: int | None = None
    column: int | None = None
    quote: str = ""
    source_key: str = ""


class TenderRequirement(MongoModel):
    tenant_id: PyObjectId
    bid_id: PyObjectId
    tender_id: PyObjectId
    created_by: PyObjectId | None = None
    source_key: str
    category: RequirementCategory = "other"
    stage: RequirementStage = "participation"
    text: str
    normalized: str = ""
    mandatory: bool = True
    gradable: bool = False
    weight: float | None = None
    criterion: str = ""
    operator: str = ""
    required_value: str = ""
    required_count: int | None = None
    lookback_years: int | None = None
    required_evidence: list[str] = Field(default_factory=list)
    source: RequirementSource = Field(default_factory=RequirementSource)
    status: RequirementStatus = "draft"
    version: int = 1
    fingerprint: str = ""
    notes: str = ""


class TenderRequirementVersion(MongoModel):
    tenant_id: PyObjectId
    bid_id: PyObjectId
    requirement_id: PyObjectId
    version: int
    snapshot: dict[str, Any] = Field(default_factory=dict)
    changed_by: PyObjectId | None = None
    reason: str = "extraction"


class RequirementSummary(BaseModel):
    bid_id: str = ""
    total: int = 0
    mandatory: int = 0
    by_category: dict[str, int] = Field(default_factory=dict)
    by_stage: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)
    requirements: list[dict[str, Any]] = Field(default_factory=list)
