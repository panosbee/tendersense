"""Tests για Φ2.3 — qualification check (core, χωρίς Mongo)."""
from __future__ import annotations

from backend.core.qualification import build_qualification_check, certs_in_text


def test_certs_in_text_detects_iso_and_gdpr():
    assert certs_in_text("Απαιτείται ISO 27001 ή ισοδύναμο") == {"ISO 27001"}
    assert certs_in_text("Συμμόρφωση GDPR και NIS2") == {"GDPR", "NIS2"}
    assert certs_in_text("σήμανση CE") == {"CE"}


def test_qualification_matched_missing_unknown():
    payload = {
        "required_documents": [
            {"name": "Πιστοποιητικό ISO 27001", "mandatory": True},
            {"name": "Πιστοποιητικό ISO 9001", "mandatory": True},
            {"name": "Υπεύθυνη δήλωση μη αποκλεισμού", "mandatory": True},
        ],
        "killer_clauses": [
            {"severity": "blocker", "description": "Ελάχιστος κύκλος εργασιών 1.000.000€ την τριετία"},
        ],
        "guarantees": [{"kind": "participation", "percentage": 2.0}],
    }
    caps = [{"name": "ISO 27001:2022", "issuer": "TÜV", "expires": "2027-06"}]
    out = build_qualification_check(certifications=caps, analyzer_payload=payload)
    assert out["counts"]["matched"] == 1
    assert out["counts"]["missing"] == 1
    assert "ISO 9001" in out["missing"][0]["needed"]
    # Υπεύθυνη δήλωση + εγγυητική = χρειάζονται επιβεβαίωση, ΟΧΙ missing
    assert out["counts"]["unknown"] >= 2
    assert out["coverage"] == 0.5
    assert out["financial_notes"]
    assert "οικονομικ" in out["financial_notes"][0]["reason"].lower()


def test_qualification_without_checkable_requirements():
    out = build_qualification_check(certifications=[], analyzer_payload={})
    assert out["coverage"] is None
    assert "επιβεβαίωση" in out["summary"] or "αυτόματα" in out["summary"]
