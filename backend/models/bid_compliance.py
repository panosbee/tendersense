from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId
from backend.models.company_knowledge import EvidenceRef

ComplianceStatus = Literal["verified", "needs_review", "missing", "non_compliant"]
CandidateType = Literal[
    "project", "personnel", "certification", "partnership",
    "document", "financial", "technical",
]


class EvidenceCandidate(BaseModel):
    candidate_type: CandidateType
    candidate_id: str
    label: str
    score: float = Field(default=0.0, ge=0.0, le=1.0)
    matched_tokens: list[str] = Field(default_factory=list)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    checks: dict[str, Any] = Field(default_factory=dict)


class BidEvidenceMatch(MongoModel):
    tenant_id: PyObjectId
    bid_id: PyObjectId
    requirement_id: PyObjectId
    candidate_type: CandidateType
    candidate_id: str
    label: str = ""
    score: float = 0.0
    matched_tokens: list[str] = Field(default_factory=list)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    checks: dict[str, Any] = Field(default_factory=dict)


class BidComplianceAssessment(MongoModel):
    tenant_id: PyObjectId
    bid_id: PyObjectId
    requirement_id: PyObjectId
    created_by: PyObjectId | None = None
    status: ComplianceStatus = "needs_review"
    confidence: float = 0.0
    matches: list[EvidenceCandidate] = Field(default_factory=list)
    gap: str = ""
    action: str = ""
    owner_role: str = "bid_manager"
    owner_user_id: PyObjectId | None = None
    due_at: datetime | None = None
    approved_by: PyObjectId | None = None
    notes: str = ""
    engine_version: str = "deterministic_v1"
