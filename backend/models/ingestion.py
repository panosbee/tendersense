"""Ingestion session model — tracks an onboarding attempt."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId
from backend.models.catalog import ProductDraft

IngestionMode = Literal["pdf", "website", "chat", "gemi"]
IngestionStatus = Literal[
    "uploading", "extracting", "normalizing", "awaiting_answers",
    "review", "approved", "discarded", "failed"
]


class UploadedFile(BaseModel):
    filename: str
    sha256: str
    size_bytes: int
    page_count: int | None = None
    storage_path: str


class CrawlLogEntry(BaseModel):
    url: str
    status: int | None = None
    bytes: int | None = None
    error: str | None = None
    at: datetime


class LLMCall(BaseModel):
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_eur: float = 0.0
    purpose: str
    timestamp: datetime
    duration_ms: int | None = None


class IngestionSession(MongoModel):
    user_id: PyObjectId

    mode: IngestionMode
    status: IngestionStatus = "uploading"

    # Mode A
    uploaded_files: list[UploadedFile] = Field(default_factory=list)

    # Mode B
    source_url: str | None = None
    pages_crawled: int = 0
    crawl_log: list[CrawlLogEntry] = Field(default_factory=list)

    # Live progress (updated during long crawl/extract for UI polling)
    progress_phase: str | None = None  # sitemap|crawling|extracting|normalizing|cpv|done
    progress_pages_done: int = 0
    progress_pages_total: int = 0
    progress_current_url: str | None = None
    progress_message: str | None = None
    progress_updated_at: datetime | None = None

    # Mode C
    chat_session_id: str | None = None
    chat_transcript: list[dict] = Field(default_factory=list)
    # Διαλογική συνέντευξη (clarifying questions) πριν την εξαγωγή
    clarifying_questions: list[str] = Field(default_factory=list)

    # Common
    raw_text_chars: int = 0
    raw_text: str | None = None  # persisted full text so we can resume normalize after a server restart
    source_chunk_count: int = 0
    source_embedding_count: int = 0
    drafts: list[ProductDraft] = Field(default_factory=list)

    llm_calls: list[LLMCall] = Field(default_factory=list)
    total_cost_eur: float = 0.0

    user_approved_count: int = 0
    user_rejected_count: int = 0
    user_edited_count: int = 0

    error_message: str | None = None
    finalized_at: datetime | None = None
    deleted_at: datetime | None = None


class IngestionStartResponse(BaseModel):
    session_id: str
    mode: IngestionMode
    status: IngestionStatus


class IngestionPreviewResponse(BaseModel):
    session_id: str
    status: IngestionStatus
    drafts: list[ProductDraft]
    total_cost_eur: float
    raw_text_chars: int
    source_chunk_count: int = 0
    source_embedding_count: int = 0
    error_message: str | None = None
    clarifying_questions: list[str] = Field(default_factory=list)
    # Live progress fields
    progress_phase: str | None = None
    progress_pages_done: int = 0
    progress_pages_total: int = 0
    progress_current_url: str | None = None
    progress_message: str | None = None
    pages_crawled: int = 0


class ApprovalRequest(BaseModel):
    approved_skus: list[str]
    edits: dict[str, ProductDraft] = Field(default_factory=dict)
