"""Catalog profile — per-user aggregate metadata derived from the catalog.

A `CatalogProfile` is a single Mongo document per user that summarises *what
domain* the user's catalog covers. It is recomputed every time the catalog
materially changes (ingestion approval, bulk activate/deactivate, manual edits)
and is used by the matcher to pre-filter tenders before expensive embedding
work.

Fields:
    domain_labels   Top-N domain labels (from the local classifier) sorted
                    by score desc. These are stable internal slugs (e.g.
                    ``medical_equipment``).
    domain_scores   Full per-label score distribution returned by the
                    classifier (label -> score in [0, 1]).
    cpv_roots       Distinct 2-digit CPV divisions present in the user's active
                    products (e.g. ``["33", "85"]`` for medical + health).
    cpv_root_counts Per-root product count, used for weighting.
    keywords        Flattened union of synonyms + technical keywords across
                    products, capped to a reasonable size for downstream use
                    in lexical pre-filtering.
    product_count   Number of active products at the time of computation.
    primary_label   The single highest-scoring domain label (convenience).
    label_display   Greek display label for the primary label (UI only).
    detector_model  Identifier of the Jina classifier model that produced the
                    distribution (for traceability when models change).
    computed_at     Timestamp of last recompute.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from backend.models.base import MongoModel, PyObjectId, utcnow


def _cpv_prefix(value: str | None) -> str:
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    if len(digits) < 2:
        return ""
    return digits[:8]


def _clean_text_list(values: list[str] | tuple[str, ...] | None, *, max_items: int = 80) -> list[str]:
    if not values:
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        text = str(raw or "").strip()
        key = text.casefold()
        if not text or key in seen:
            continue
        seen.add(key)
        cleaned.append(text[:120])
        if len(cleaned) >= max_items:
            break
    return cleaned


class DomainPolicyAmbiguousPrefix(BaseModel):
    prefix: str
    required_terms: list[str] = Field(default_factory=list)
    excluded_terms: list[str] = Field(default_factory=list)
    reason: str = ""

    @field_validator("prefix", mode="before")
    @classmethod
    def _normalize_prefix(cls, value: object) -> str:
        return _cpv_prefix(str(value or ""))

    @field_validator("required_terms", "excluded_terms", mode="before")
    @classmethod
    def _normalize_terms(cls, value: object) -> list[str]:
        if isinstance(value, (list, tuple)):
            return _clean_text_list([str(item) for item in value], max_items=40)
        return []


class DomainPolicy(BaseModel):
    policy_version: int = 1
    target_domain: str = ""
    policy_summary: str = ""
    allowed_cpv_prefixes: list[str] = Field(default_factory=list)
    blocked_cpv_prefixes: list[str] = Field(default_factory=list)
    ambiguous_cpv_prefixes: list[DomainPolicyAmbiguousPrefix] = Field(default_factory=list)
    positive_domain_terms: list[str] = Field(default_factory=list)
    negative_domain_terms: list[str] = Field(default_factory=list)
    evidence_cpv_codes: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    model: str | None = None
    taxonomy_source: str | None = None
    taxonomy_code_count: int = 0
    generated_at: datetime = Field(default_factory=utcnow)

    @field_validator("allowed_cpv_prefixes", "blocked_cpv_prefixes", "evidence_cpv_codes", mode="before")
    @classmethod
    def _normalize_prefixes(cls, value: object) -> list[str]:
        if not isinstance(value, (list, tuple)):
            return []
        seen: set[str] = set()
        normalized: list[str] = []
        for item in value:
            prefix = _cpv_prefix(str(item or ""))
            if not prefix or prefix in seen:
                continue
            seen.add(prefix)
            normalized.append(prefix)
        return normalized

    @field_validator("positive_domain_terms", "negative_domain_terms", mode="before")
    @classmethod
    def _normalize_terms(cls, value: object) -> list[str]:
        if isinstance(value, (list, tuple)):
            return _clean_text_list([str(item) for item in value])
        return []


class CatalogProfile(MongoModel):
    user_id: PyObjectId

    domain_labels: list[str] = Field(default_factory=list)
    domain_scores: dict[str, float] = Field(default_factory=dict)
    primary_label: str | None = None
    label_display: str | None = None

    cpv_roots: list[str] = Field(default_factory=list)
    cpv_root_counts: dict[str, int] = Field(default_factory=dict)
    # Χειροκίνητη επιλογή ομάδων ΚΗΜΔΗΣ από τον χρήστη. Όταν μη-κενό,
    # ΚΕΡΔΙΖΕΙ του αυτόματου detection στο domain pre-filtering.
    manual_cpv_roots: list[str] = Field(default_factory=list)

    keywords: list[str] = Field(default_factory=list)

    product_count: int = 0
    detector_model: str | None = None
    domain_policy: DomainPolicy | None = None
    computed_at: datetime = Field(default_factory=utcnow)

    def to_mongo(self) -> dict[str, Any]:  # type: ignore[override]
        data = super().to_mongo()
        # Mongo cannot store keys with dots, but our keys are alnum slugs/digits.
        return data
