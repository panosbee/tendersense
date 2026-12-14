"""AI agent reports — structured output produced by the analyzer agents.

A single ``AgentReport`` document captures everything one agent (analyzer,
price-intelligence, drafter) produced for a specific tender.  Stored in the
``agent_reports`` collection so that:

- The UI can render the latest report instantly without re-running the LLM.
- Background jobs can detect "stale" reports and refresh them.
- Cost / token telemetry is queryable per user / per month.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId, utcnow

AgentKind = Literal[
    "tender_analyzer",
    "price_intelligence",
    "proposal_drafter",
    "compliance_matrix",
    "draft_package",
    "bid_no_bid",
    "competitor_intelligence",
    "deep_competitor_research",
]
AgentStatus = Literal["pending", "running", "completed", "failed"]


# ── Tender Analyzer schema ─────────────────────────────────────────────────
class RequiredDocument(BaseModel):
    name: str            # π.χ. "Πιστοποιητικό CE"
    mandatory: bool = True
    notes: str | None = None  # συγκεκριμένα requirements / σύντομο context


class GuaranteeRequirement(BaseModel):
    kind: Literal["participation", "performance", "advance_payment", "other"]
    amount_eur: float | None = None
    percentage: float | None = None  # π.χ. 2.0 για 2% επί του προϋπολογισμού
    duration_months: int | None = None
    notes: str | None = None


class KillerClause(BaseModel):
    """Όρος που μπορεί να αποκλείσει τον προμηθευτή από συμμετοχή."""

    severity: Literal["blocker", "warning", "info"]
    description: str
    recommendation: str | None = None


class TenderItemAnalysis(BaseModel):
    """Item-level breakdown extracted from the διακήρυξη body / annex."""

    description: str
    quantity: float | None = None
    unit: str | None = None
    cpv: str | None = None
    estimated_unit_price_eur: float | None = None
    technical_specs: str | None = None  # raw highlights from the spec section


class CatalogMatch(BaseModel):
    """A user catalog product that matches a specific tender item."""

    sku: str
    product_name: str
    tender_item_description: str
    confidence: float  # 0..1
    rationale: str | None = None


class TenderAnalysisPayload(BaseModel):
    """The full structured analysis produced by the Tender Analyzer agent."""

    summary_gr: str  # 4-6 προτάσεις executive summary στα Ελληνικά

    # Hard requirements / red tape
    required_documents: list[RequiredDocument] = Field(default_factory=list)
    guarantees: list[GuaranteeRequirement] = Field(default_factory=list)
    killer_clauses: list[KillerClause] = Field(default_factory=list)

    # Logistics
    delivery_terms: str | None = None
    delivery_location: str | None = None
    delivery_deadline_days: int | None = None
    payment_terms: str | None = None

    # Procedure metadata
    procedure_type: str | None = None       # "ανοικτός", "συνοπτικός", "απευθείας ανάθεση"
    award_criterion: str | None = None      # "πλέον συμφέρουσα", "χαμηλότερη τιμή"
    sample_required: bool = False
    sample_notes: str | None = None

    # Items + matching
    extracted_items: list[TenderItemAnalysis] = Field(default_factory=list)
    catalog_matches: list[CatalogMatch] = Field(default_factory=list)

    # Decision support
    participation_score: float = 0.0  # 0..1 (πιθανότητα να αξίζει η συμμετοχή)
    participation_rationale: str | None = None
    win_probability_hint: float | None = None  # ενημερωτικά, 0..1


# ── Price Intelligence schema ──────────────────────────────────────────────
class HistoricalAward(BaseModel):
    """Ένας ιστορικός ανάθεση από Διαύγεια — βάση για price benchmarking."""

    ada: str
    subject: str
    organization_label: str | None = None
    decision_type: str | None = None
    issue_date: datetime | None = None
    amount_eur: float | None = None
    contractor_name: str | None = None
    cpv: list[str] | None = None
    url: str | None = None
    relevance_score: float = 0.0   # 0..1 — πόσο σχετικό με το τρέχον item


class PriceRecommendation(BaseModel):
    """Σύσταση τιμής για συγκεκριμένο item της διακήρυξης."""

    tender_item_description: str
    quantity: float | None = None
    unit: str | None = None

    # Αγοραίες αναφορές (από Διαύγεια)
    historical_min_eur: float | None = None
    historical_max_eur: float | None = None
    historical_median_eur: float | None = None
    historical_count: int = 0

    # Συστάσεις
    recommended_unit_price_eur: float | None = None
    recommended_total_eur: float | None = None
    confidence: Literal["high", "medium", "low"] = "low"
    rationale: str  # γιατί προτείνεται αυτή η τιμή

    # Συγκεκριμένοι ανταγωνιστές που έχουν κερδίσει παρόμοια
    top_competitors: list[str] = Field(default_factory=list)


class PriceIntelligencePayload(BaseModel):
    """Πλήρης price-intel ανάλυση για όλο το tender."""

    summary_gr: str  # 3-5 προτάσεις: τι λέει η αγορά για αυτό το διαγωνισμό

    # Συνολική εικόνα
    estimated_budget_eur: float | None = None  # από τη διακήρυξη
    suggested_total_bid_eur: float | None = None  # τι να προσφέρουμε
    suggested_discount_pct: float | None = None    # έκπτωση από προϋπ/σμό

    # Ανά item
    item_recommendations: list[PriceRecommendation] = Field(default_factory=list)

    # Ανταγωνιστική εικόνα
    frequent_winners: list[str] = Field(default_factory=list)
    authority_history_note: str | None = None  # ποιους προτιμάει ο φορέας

    # Metadata
    historical_awards: list[HistoricalAward] = Field(default_factory=list)
    queries_executed: list[str] = Field(default_factory=list)


# ── Proposal Drafter schema ────────────────────────────────────────────────
class ProposalSection(BaseModel):
    """Ένα κεφάλαιο του προσχεδίου (cover letter, compliance, pricing, ...)."""

    key: str        # 'cover_letter', 'company_intro', 'compliance', 'pricing', 'delivery'
    title: str      # Greek title για UI
    body_md: str    # Greek Markdown content


class ProposalChecklistItem(BaseModel):
    label: str
    required: bool = True
    have_it: bool | None = None  # null = δεν ξέρουμε, True/False = explicit
    notes: str | None = None


class ProposalGap(BaseModel):
    """Έλλειψη του προμηθευτή έναντι των απαιτήσεων."""

    severity: Literal["blocker", "warning", "info"]
    description: str
    mitigation: str | None = None  # τι μπορεί να κάνει ο προμηθευτής


class ProposalDraftPayload(BaseModel):
    """Πλήρες tender-level προσχέδιο πρότασης."""

    summary_gr: str  # 2-4 προτάσεις: τι προτείνουμε & γιατί

    # Recommendation
    should_participate: bool
    confidence: Literal["high", "medium", "low"] = "medium"
    decision_rationale: str

    # Το προσχέδιο της προσφοράς (για copy-paste)
    sections: list[ProposalSection] = Field(default_factory=list)

    # Στρατηγική
    suggested_total_price_eur: float | None = None
    suggested_discount_pct: float | None = None
    pricing_strategy: str | None = None  # "aggressive", "competitive", "premium"

    # Risk / preparation
    gaps: list[ProposalGap] = Field(default_factory=list)
    checklist: list[ProposalChecklistItem] = Field(default_factory=list)
    estimated_prep_hours: float | None = None


# ── Compliance Matrix schema ──────────────────────────────────────────────
ComplianceRowStatus = Literal[
    "met", "partial", "missing", "needs_review", "not_applicable"
]
ComplianceOverallStatus = Literal["ready", "needs_review", "blocked"]


class ComplianceEvidenceRef(BaseModel):
    sku: str
    product_name: str
    document_id: str | None = None
    filename: str | None = None
    page_number: int | None = None
    fact_key: str | None = None
    fact_value: str | None = None
    quote: str
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class ComplianceMatrixRow(BaseModel):
    tender_item_description: str
    requirement: str
    requirement_type: Literal[
        "technical", "certification", "document", "delivery", "commercial", "other"
    ] = "technical"
    sku: str | None = None
    product_name: str | None = None
    status: ComplianceRowStatus
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence: list[ComplianceEvidenceRef] = Field(default_factory=list)
    gap: str | None = None
    action: str | None = None
    risk_level: Literal["low", "medium", "high"] = "medium"
    # RAG grounding από το πλήρες τεύχος (Φ2.3+#1): σελίδα + απόσπασμα
    tender_page: int | None = None
    tender_clause: str | None = None


class ComplianceProductCoverage(BaseModel):
    sku: str
    product_name: str
    knowledge_completeness: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence_count: int = 0
    linked_documents: int = 0
    status: Literal["covered", "thin", "missing"] = "missing"


class ComplianceMatrixPayload(BaseModel):
    summary_gr: str
    overall_status: ComplianceOverallStatus = "needs_review"
    coverage_score: float = Field(default=0.0, ge=0.0, le=1.0)
    requirements_total: int = 0
    requirements_met: int = 0
    requirements_partial: int = 0
    requirements_missing: int = 0
    requirements_needing_review: int = 0
    evidence_documents_analyzed: int = 0
    product_coverage: list[ComplianceProductCoverage] = Field(default_factory=list)
    rows: list[ComplianceMatrixRow] = Field(default_factory=list)
    gaps: list[ProposalGap] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    judge_model: str | None = None
    evidence_lock_passed: bool = False
    judge_fallback: bool = False
    validation_notes: list[str] = Field(default_factory=list)


# ── Evidence-backed Draft Package schema ──────────────────────────────────
class DraftPackageEvidenceRef(BaseModel):
    sku: str | None = None
    product_name: str | None = None
    filename: str | None = None
    page_number: int | None = None
    quote: str
    requirement: str | None = None


class DraftPackagePayload(BaseModel):
    summary_gr: str
    package_status: Literal["ready", "needs_work", "blocked"] = "needs_work"
    compliance_status: ComplianceOverallStatus = "needs_review"
    coverage_score: float = Field(default=0.0, ge=0.0, le=1.0)
    tender_title: str
    authority_name: str
    sections: list[ProposalSection] = Field(default_factory=list)
    checklist: list[ProposalChecklistItem] = Field(default_factory=list)
    gaps: list[ProposalGap] = Field(default_factory=list)
    evidence_refs: list[DraftPackageEvidenceRef] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    source_report_ids: dict[str, str] = Field(default_factory=dict)


# ── Bid / No-Bid decision schema ──────────────────────────────────────────
BidDecision = Literal["bid", "bid_with_conditions", "defer", "no_bid"]


class BidDecisionFactor(BaseModel):
    key: str
    label: str
    score: float = Field(default=0.0, ge=0.0, le=1.0)
    weight: float = Field(default=0.0, ge=0.0, le=1.0)
    impact: Literal["positive", "neutral", "negative"] = "neutral"
    rationale: str
    source_kind: AgentKind | None = None


class BidDecisionBlocker(BaseModel):
    severity: Literal["blocker", "warning", "info"] = "warning"
    description: str
    mitigation: str | None = None
    source_kind: AgentKind | None = None


class BidNoBidPayload(BaseModel):
    summary_gr: str
    decision: BidDecision = "defer"
    confidence: Literal["high", "medium", "low"] = "medium"
    decision_score: float = Field(default=0.0, ge=0.0, le=1.0)
    win_probability_hint: float | None = Field(default=None, ge=0.0, le=1.0)
    readiness_score: float = Field(default=0.0, ge=0.0, le=1.0)
    compliance_score: float = Field(default=0.0, ge=0.0, le=1.0)
    commercial_score: float = Field(default=0.0, ge=0.0, le=1.0)
    competition_score: float = Field(default=0.0, ge=0.0, le=1.0)
    time_pressure_score: float = Field(default=0.0, ge=0.0, le=1.0)
    factors: list[BidDecisionFactor] = Field(default_factory=list)
    blockers: list[BidDecisionBlocker] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    source_report_ids: dict[str, str] = Field(default_factory=dict)


# ── Competitor Intelligence schema ─────────────────────────────────────────
class CompetitorProfile(BaseModel):
    """Προφίλ ενός ανταγωνιστή για συγκεκριμένο φορέα."""

    name: str
    awards_count: int = 0
    total_value_eur: float | None = None
    avg_value_eur: float | None = None
    last_award_date: datetime | None = None
    win_categories: list[str] = Field(default_factory=list)  # CPV/topic clusters
    is_frequent_winner: bool = False  # ≥3 awards / ≥20% του total volume
    threat_level: Literal["high", "medium", "low"] = "medium"
    notes: str | None = None  # σύντομη παρατήρηση από το LLM


class CompetitorIntelligencePayload(BaseModel):
    """Authority-level competitor analysis για συγκεκριμένο tender."""

    authority_name: str
    authority_organization_id: str | None = None

    # Aggregate stats από Διαύγεια
    awards_analyzed: int = 0
    total_volume_eur: float | None = None
    distinct_contractors: int = 0
    period_start: datetime | None = None
    period_end: datetime | None = None

    # Top competitors
    top_competitors: list[CompetitorProfile] = Field(default_factory=list)

    # Στρατηγικές παρατηρήσεις
    summary_gr: str
    market_concentration: Literal["monopoly", "oligopoly", "competitive", "fragmented", "unknown"] = "competitive"
    concentration_note: str | None = None  # π.χ. "Top-3 ανάδοχοι κερδίζουν 80%"
    win_strategy: str | None = None  # πώς να ξεπεραστούν οι κορυφαίοι ανταγωνιστές
    recommendations: list[str] = Field(default_factory=list)


# ── Generic AgentReport document ───────────────────────────────────────────


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_eur: float = 0.0
    model: str | None = None


class AgentReport(MongoModel):
    tender_id: PyObjectId           # Tender._id
    user_id: PyObjectId | None = None  # Optional: report scoped to a specific catalog
    kind: AgentKind
    status: AgentStatus = "pending"

    # The actual structured output.  Schema depends on `kind`.
    payload: dict[str, Any] = Field(default_factory=dict)

    # Inputs that produced this report (for reproducibility / cache busting).
    inputs_fingerprint: str | None = None  # hash of (tender, pdf_text, catalog_skus)
    pdf_pages: int | None = None
    pdf_chars: int | None = None
    pdf_used_ocr_pages: list[int] = Field(default_factory=list)

    usage: TokenUsage = Field(default_factory=TokenUsage)
    error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_seconds: float | None = None

    def mark_started(self) -> None:
        self.status = "running"
        self.started_at = utcnow()

    def mark_completed(self) -> None:
        self.status = "completed"
        self.completed_at = utcnow()
        if self.started_at:
            self.duration_seconds = (
                self.completed_at - self.started_at
            ).total_seconds()

    def mark_failed(self, error: str) -> None:
        self.status = "failed"
        self.error = error
        self.completed_at = utcnow()
        if self.started_at:
            self.duration_seconds = (
                self.completed_at - self.started_at
            ).total_seconds()
