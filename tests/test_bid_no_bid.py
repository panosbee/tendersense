"""Tests — bid_no_bid: «ατεκμηρίωτο ≠ απόρριψη» (neutral compliance floor)."""
from __future__ import annotations

from backend.core.agents.bid_no_bid import _build_payload
from backend.models.tender import Tender


def _tender() -> Tender:
    return Tender(source="manual", source_id="t1", authority_name="Δήμος", title="Έργο")


def _analyzer() -> dict:
    return {"payload": {"participation_score": 0.8, "killer_clauses": []}}


def _compliance(*, missing: int) -> dict:
    return {"payload": {
        "overall_status": "needs_review",
        "coverage_score": 0.2,
        "requirements_missing": missing,
        "summary_gr": "Ο έλεγχος βασίζεται ΜΟΝΟ στις απαιτήσεις του έργου.",
        "gaps": [],
        "recommended_actions": [],
    }}


def _build(compliance: dict):
    return _build_payload(
        tender=_tender(),
        analyzer=_analyzer(),
        compliance=compliance,
        pricing=None,
        competitors=None,
        draft_package=None,
        match_score=0.93,
        match_rationale="Υψηλό match",
    )


def _factor(payload, key: str):
    for factor in payload.factors:
        if getattr(factor, "key", None) == key or (isinstance(factor, dict) and factor.get("key") == key):
            return factor
    raise AssertionError(f"factor {key} not found")


def test_unverified_compliance_gets_neutral_floor():
    payload = _build(_compliance(missing=0))
    factor = _factor(payload, "compliance")
    score = getattr(factor, "score", None) if not isinstance(factor, dict) else factor["score"]
    rationale = getattr(factor, "rationale", "") if not isinstance(factor, dict) else factor.get("rationale", "")
    assert score == 0.5
    assert "Ατεκμηρίωτο" in (rationale or "")


def test_missing_requirements_no_floor():
    payload = _build(_compliance(missing=2))
    factor = _factor(payload, "compliance")
    score = getattr(factor, "score", None) if not isinstance(factor, dict) else factor["score"]
    assert score == 0.2


def test_decision_improves_when_unverified():
    with_floor = _build(_compliance(missing=0))
    without = _build(_compliance(missing=2))
    assert with_floor.decision_score > without.decision_score
