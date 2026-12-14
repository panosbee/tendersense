"""Tender model — output of the crawling layer."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId, utcnow

TenderStatus = Literal["active", "completed", "cancelled", "draft", "duplicate"]
TenderSource = Literal["isupplies", "eshdis", "diavgeia", "kimdis", "manual"]


class TenderItem(BaseModel):
    description: str
    quantity: float | None = None
    unit: str | None = None
    cpv_codes: list[str] = Field(default_factory=list)


class TenderAttachment(BaseModel):
    """Reference to a file attached on the source portal (PDF, DOCX, ...)."""

    filename: str
    url: str
    sha256: str | None = None
    local_path: str | None = None  # set after download
    size_bytes: int | None = None
    downloaded_at: datetime | None = None


class Tender(MongoModel):
    source: TenderSource
    source_id: str  # external id within the source (e.g. iSupplies competition id)
    authority_id: PyObjectId | None = None
    authority_name: str
    authority_subdomain: str | None = None  # for iSupplies (e.g. "pagni")

    title: str
    description: str = ""
    cpv_codes: list[str] = Field(default_factory=list)
    items: list[TenderItem] = Field(default_factory=list)

    status: TenderStatus = "active"
    estimated_value_eur: float | None = None
    requires_sample: bool = False

    published_at: datetime | None = None
    bid_start: datetime | None = None
    deadline: datetime | None = None  # bid_end

    url: str | None = None
    attachments: list[TenderAttachment] = Field(default_factory=list)

    # Source-specific metadata (raw label/value pairs from detail page,
    # contact info, award criterion, ALE etc.). Free-form to stay portable.
    extra_metadata: dict[str, Any] = Field(default_factory=dict)

    # Crawler bookkeeping
    last_seen_at: datetime = Field(default_factory=utcnow)
    last_detail_fetch_at: datetime | None = None
    detail_fetched: bool = False
    fetch_failures: int = 0

    embedding_id: str | None = None

    # Jina Reader enrichment: when the source portal exposes only a thin
    # title (no description, no items), we fetch the public detail page
    # through Jina Reader to extract LLM-friendly text. Stored separately
    # so we never overwrite the original ``description`` from the crawler.
    enriched_text: str = ""
    enriched_at: datetime | None = None
    enriched_source_url: str | None = None
