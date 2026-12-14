from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId

ProposalSectionStatus = Literal["draft", "reviewed", "approved", "stale"]


class ProposalCitation(BaseModel):
    label: str = ""
    document_id: PyObjectId | None = None
    page_number: int | None = None
    quote: str = ""


class BidProposalSection(MongoModel):
    tenant_id: PyObjectId
    bid_id: PyObjectId
    tender_id: PyObjectId
    created_by: PyObjectId | None = None
    section_key: str
    title: str
    body_md: str = ""
    citations: list[ProposalCitation] = Field(default_factory=list)
    requirement_ids: list[str] = Field(default_factory=list)
    status: ProposalSectionStatus = "draft"
    version: int = 1
    model: str = ""
    gaps: list[str] = Field(default_factory=list)
    approved_by: PyObjectId | None = None


class ProposalCompositionSection(BaseModel):
    key: str
    title: str = ""
    body_md: str = ""
    citations: list[str] = Field(default_factory=list)


class ProposalCompositionPayload(BaseModel):
    summary_gr: str = ""
    sections: list[ProposalCompositionSection] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
