"""Tests: EPRM adapter — normalize ΑΕΠΟ (χωρίς API)."""
from __future__ import annotations

from backend.core.investsense.sources.eprm import EprmAdapter

_ITEM = {
    "id": 50586,
    "type": "AEPO_RENEWAL",
    "outcome": "extension",
    "doc_ada": "Τ4Φ5ΟΛ1Φ-Ε81Χ",
    "doc_protocol": "73667",
    "diavgeia_doc_url": ("https://diavgeia.gov.gr/luminapi/api/decisions/"
                         "Τ4Φ5ΟΛ1Φ-Ε81Χ/document.pdf"),
    "issued_at": "2026-10-01 00:00:00",
    "published_at": "2026-10-02 10:05:14",
    "license_authority": {"id": 10,
                          "name": "Τμήμα Περιβαλλοντικού Σχεδιασμού Πελοποννήσου"},
    "application_name": "Μονάδα επεξεργασίας αποβλήτων",
}


def test_normalize_aepo():
    adapter = EprmAdapter()
    sig = adapter.normalize(_ITEM)
    assert sig is not None
    assert sig["source_id"] == "eprm-50586"
    assert sig["signal_type"] == "environmental_permit"
    assert sig["stage"] == "planning"
    assert sig["ada"] == "Τ4Φ5ΟΛ1Φ-Ε81Χ"
    assert "Ανανέωση ΑΕΠΟ" in sig["title"]
    assert "Μονάδα επεξεργασίας" in sig["title"]
    assert sig["authority"].startswith("Τμήμα Περιβαλλοντικού")
    assert sig["source_url"].startswith("https://diavgeia.gov.gr/")
    assert sig["observed_at"] is not None
    assert sig["observed_at"].year == 2026


def test_normalize_minimal():
    adapter = EprmAdapter()
    sig = adapter.normalize({"id": 1, "type": "aepo",
                             "doc_protocol": "100"})
    assert sig is not None
    assert "πρωτ. 100" in sig["title"]
    assert "ΗΠΜ" in sig["authority"]


def test_normalize_rejects_no_id():
    adapter = EprmAdapter()
    assert adapter.normalize({}) is None
    assert adapter.normalize({"type": "aepo"}) is None


def test_eprm_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert "eprm" in ADAPTERS
    assert len(ADAPTERS) == 10
