"""Tests Φ2.3+ — company capabilities ως evidence στο Compliance Matrix."""
from __future__ import annotations

from backend.core.agents.compliance_matrix import (
    _build_no_evidence_payload,
    _document_row_from_capabilities,
)
from backend.models.base import PyObjectId
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender

CAPS = {"certifications": [{"name": "ISO 27001:2022"}, {"name": "ISO 9001:2015"}]}


def _product(kind: str = "service") -> CatalogProduct:
    return CatalogProduct(
        user_id=PyObjectId("507f1f77bcf86cd799439011"),
        sku="SVC-1",
        name="Υπηρεσίες IT",
        kind=kind,
    )


def _tender() -> Tender:
    return Tender(source="manual", source_id="t1", authority_name="Δήμος", title="Έργο")


def test_document_row_met_from_declared_cert():
    row = _document_row_from_capabilities("Πιστοποιητικό ISO 27001", CAPS)
    assert row is not None
    assert row["status"] == "met"
    assert row["evidence"]
    assert row["risk_level"] == "low"


def test_document_row_missing_when_not_declared():
    row = _document_row_from_capabilities("Πιστοποιητικό ISO 14001", CAPS)
    assert row is not None
    assert row["status"] == "missing"
    assert "ISO 14001" in row["gap"]
    assert "/capabilities" in row["action"]


def test_document_row_non_cert_gets_specific_action_with_knowledge_link():
    """Ούτε cert ούτε ανεβασμένο έγγραφο → ΑΤΕΚΜΗΡΙΩΤΟ με «τι λείπει» + link."""
    row = _document_row_from_capabilities(
        "Υπεύθυνη δήλωση μη αποκλεισμού", CAPS,
        knowledge_docs=[], base_url="https://tendersense.gr",
    )
    assert row is not None
    assert row["status"] == "needs_review"
    assert "https://tendersense.gr/knowledge" in row["action"]
    assert "ΑΤΕΚΜΗΡΙΩΤΟ" in row["gap"]


def test_document_row_unknown_non_doc_requirement_returns_none():
    assert _document_row_from_capabilities("Εγγύηση καλής εκτέλεσης λογισμικού XYZ", CAPS) is not None
    assert _document_row_from_capabilities("τεχνική περιγραφή χωρίς τύπο", CAPS) is None


def test_no_evidence_payload_service_with_capabilities():
    analyzer = {
        "extracted_items": [
            {"description": "Υπηρεσίες υποστήριξης", "technical_specs": "SLA 24/7"},
        ],
        "required_documents": [
            {"name": "Πιστοποιητικό ISO 27001", "mandatory": True},
            {"name": "Υπεύθυνη δήλωση", "mandatory": True},
        ],
        "guarantees": [{"kind": "participation", "percentage": 2.0, "amount_eur": 19480}],
    }
    payload = _build_no_evidence_payload(
        _tender(), {"p1": _product("service")}, [], analyzer, CAPS
    )
    assert payload.requirements_met >= 1
    assert payload.coverage_score > 0
    # Ατεκμηρίωτο ≠ missing: τα τεχνικά μένουν needs_review, όχι missing
    assert any(r.status == "needs_review" for r in payload.rows)
    # Η εγγυητική εμφανίζεται ως υποχρέωση έργου
    assert any("Εγγυητική" in r.requirement for r in payload.rows)
    # service-aware action — όχι «datasheet»
    actions = " ".join(payload.recommended_actions)
    assert "capabilities" in actions
    assert "datasheet" not in actions.lower()


def test_optional_cert_requirement_is_needs_review_not_missing():
    analyzer = {
        "extracted_items": [],
        "required_documents": [
            {"name": "Πιστοποιητικό ISO 14001", "mandatory": False},
        ],
    }
    payload = _build_no_evidence_payload(
        _tender(), {"p1": _product("service")}, [], analyzer, CAPS
    )
    row = next(r for r in payload.rows if "ISO 14001" in r.requirement)
    assert row.status == "needs_review"


def test_no_evidence_payload_product_keeps_datasheet_wording():
    analyzer = {
        "extracted_items": [{"description": "Γάντια", "technical_specs": "EN 455"}],
        "required_documents": [],
    }
    payload = _build_no_evidence_payload(
        _tender(), {"p1": _product("product")}, [], analyzer, CAPS
    )
    actions = " ".join(payload.recommended_actions)
    assert "Knowledge Base" in actions


class _FakeDoc:
    def __init__(self, filename: str, summary: str = "", document_type: str | None = None):
        self.filename = filename
        self.summary_gr = summary
        self.document_type = document_type
        self.facts: list = []
        self.certifications: list = []


def test_knowledge_doc_match_insurance_becomes_met():
    doc = _FakeDoc(
        "asfalistirio_2026.pdf",
        "Ασφαλιστήριο επαγγελματικής αστικής ευθύνης έως 1.000.000 €.",
        "insurance",
    )
    row = _document_row_from_capabilities(
        "Ασφαλιστήριο επαγγελματικής αστικής ευθύνης", CAPS,
        knowledge_docs=[doc], base_url="https://tendersense.gr",
    )
    assert row is not None
    assert row["status"] == "met"
    assert "asfalistirio_2026.pdf" in row["evidence"][0]["quote"]


def test_knowledge_doc_mismatch_stays_unverified_with_link():
    doc = _FakeDoc("brochure.pdf", "Διαφημιστικό φυλλάδιο προϊόντων", "brochure")
    row = _document_row_from_capabilities(
        "Ασφαλιστήριο επαγγελματικής αστικής ευθύνης", CAPS,
        knowledge_docs=[doc], base_url="https://tendersense.gr",
    )
    assert row is not None
    assert row["status"] == "needs_review"
    assert "https://tendersense.gr/knowledge" in row["action"]
