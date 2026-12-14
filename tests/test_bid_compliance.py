from __future__ import annotations

from bson import ObjectId

from backend.core.bid_compliance.service import _assessment, _candidates


def _requirement(category: str, text: str) -> dict:
    return {
        "tenant_id": ObjectId(),
        "bid_id": ObjectId(),
        "_id": ObjectId(),
        "category": category,
        "stage": "technical",
        "text": text,
    }


def test_technical_requirement_matches_capability_as_needs_review():
    requirement = _requirement("technical_specification", "??????? data center ?? SLA 24/7")
    pool = [("technical", {
        "_id": ObjectId(),
        "title": "????????? data center",
        "description": "??????? ??? SLA 24/7",
        "verification_status": "declared",
    })]
    candidates = _candidates(requirement, pool)
    assert candidates
    assessment = _assessment(requirement, candidates, {})
    assert assessment.status == "needs_review"
    assert assessment.matches[0].candidate_type == "technical"
    assert assessment.owner_role == "technical"


def test_missing_guarantee_is_missing_not_verified():
    requirement = _requirement("guarantee", "????????? ?????????? 2%")
    assessment = _assessment(requirement, [], {})
    assert assessment.status == "missing"
    assert assessment.action
    assert assessment.owner_role == "finance"


def test_document_evidence_is_candidate_not_auto_verified():
    requirement = _requirement("participation_document", "????????????? ISO 27001")
    pool = [("certification", {
        "_id": ObjectId(),
        "name": "ISO 27001",
        "standard": "ISO/IEC 27001",
        "verification_status": "declared",
    })]
    candidates = _candidates(requirement, pool)
    assessment = _assessment(requirement, candidates, {})
    assert assessment.status == "needs_review"
    assert assessment.matches
    assert assessment.matches[0].candidate_type == "certification"
