"""Match model — a tender ↔ catalog product hybrid score record."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId, utcnow

MatchUserStatus = Literal[
    "new",          # Not yet reviewed by user
    "interested",   # User wants to bid
    "dismissed",    # User rejected the match
    "drafted",      # A proposal draft has been generated
    "submitted",    # Final offer sent
    "won",          # Awarded
    "lost",         # Lost
]

MatchGateDecision = Literal["compatible", "possible_equivalent", "incompatible"]
# candidate = quick deterministic match (ορατό, πριν το AI gate)
# verified  = πέρασε AI gate | rejected = απορρίφθηκε από AI gate
MatchGateStatus = Literal["candidate", "verified", "rejected"]


class ScoreBreakdown(BaseModel):
    """Hybrid score components — weights live in the matcher engine.

    Final formula (matcher engine v2, May 2026):
        final = 0.15 * embed + 0.15 * rerank + 0.20 * keyword
              + 0.25 * cpv + 0.25 * calibrated_ai_confidence
    """

    # Primary signals (drive ``final``)
    embed: float = 0.0          # cosine similarity from Chroma (0..1)
    rerank: float = 0.0         # Jina reranker relevance (0..1)
    ai_confidence: float = 0.0  # match_gate confidence (0..1, 0 if gate skipped)

    # Legacy / explainability signals (kept for UI and LLM prompts)
    cpv: float = 0.0
    keyword: float = 0.0
    semantic: float = 0.0       # alias kept for backwards compat (=embed)
    final: float = 0.0

    # Φ1.2 — ντετερμινιστική επικάλυψη ΕΝΝΟΙΩΝ (ICT taxonomy + domain lexicons)
    concept: float = 0.0
    matched_concepts: list[str] = Field(default_factory=list)

    # For explainability
    matched_cpv_codes: list[str] = Field(default_factory=list)
    matched_keywords: list[str] = Field(default_factory=list)


class Match(MongoModel):
    user_id: PyObjectId
    tender_id: PyObjectId
    product_id: PyObjectId

    # Snapshots so the inbox renders without joins
    tender_source: str
    tender_source_id: str
    tender_title: str
    tender_authority_name: str
    tender_deadline: datetime | None = None
    tender_published_at: datetime | None = None
    tender_estimated_value_eur: float | None = None
    tender_url: str | None = None

    # Γεωγραφικά/ταξινομικά snapshots για φιλτράρισμα χωρίς joins
    # (Φ0.1 — advanced filters). Backfill: scripts/backfill_match_snapshots.py
    tender_cpv_codes: list[str] = Field(default_factory=list)
    tender_authority_id: PyObjectId | None = None
    tender_region: str | None = None
    tender_contract_type: str | None = None

    product_sku: str
    product_name: str
    # Φ2.2: «product» ή «service» — snapshot για φίλτρα/badges/agents
    product_kind: Literal["product", "service"] = "product"

    score: float = 0.0
    score_breakdown: ScoreBreakdown = Field(default_factory=ScoreBreakdown)
    gate_status: MatchGateStatus = "verified"
    ai_gate_decision: MatchGateDecision | None = None
    ai_gate_confidence: float | None = None
    ai_gate_reason: str = ""
    ai_gate_required_item: str | None = None
    ai_gate_offered_item: str | None = None
    ai_gate_matched_concepts: list[str] = Field(default_factory=list)
    ai_gate_missing_requirements: list[str] = Field(default_factory=list)
    ai_gate_risk_level: Literal["low", "medium", "high"] | None = None
    ai_gate_cost_eur: float = 0.0
    matched_at: datetime = Field(default_factory=utcnow)

    # BI cross-feed: συμβάσεις ΚΗΜΔΗΣ που λήγουν σύντομα και σχετίζονται
    # με το tender (πιθανή ανανέωση προμήθειας). Δεν αλλάζει το score.
    expiry_radar_hits: list[dict] = Field(default_factory=list)

    user_status: MatchUserStatus = "new"
    user_notes: str = ""
    user_feedback_at: datetime | None = None

    notified_at: datetime | None = None  # set when push/email/telegram fires
