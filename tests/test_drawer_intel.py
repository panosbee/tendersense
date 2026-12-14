"""Tests for the drawer's financial/intel payload shaping."""

from __future__ import annotations

from backend.api.drawer import _compact_finding, _financial_payload
from backend.core.investsense.tender_facts import _fin_compact


def test_financial_payload_keeps_source_and_ratios():
    doc = {
        "has_financials": True,
        "company_name": "TEST AE",
        "year": 2025,
        "source": "financialreports",
        "provider": "financialreports.eu",
        "extracted_at": "2026-10-01T00:00:00+00:00",
        "source_url": "https://example.test/filing",
        "statements": {
            "income": {"revenue": 1000, "net_income": 100},
            "balance": {"equity": 500, "total_debt": 250, "cash": 50},
            "cashflow": {"operating_cf": 120, "capex": 20},
        },
        "ratios": {
            "net_margin": {"value": 0.1},
            "current_ratio": {"value": 1.5},
        },
        "missing": ["roa"],
        "disclaimer": "vendor data",
    }
    payload = _financial_payload(doc)
    assert payload["available"] is True
    assert payload["source_label"] == "FinancialFilings.eu"
    assert payload["revenue"] == 1000
    assert payload["net_income"] == 100
    assert payload["free_cash_flow"] == 100
    assert payload["ratios"]["net_margin"] == 0.1
    assert payload["ratios"]["current_ratio"] == 1.5
    assert payload["missing"] == ["roa"]


def test_financial_payload_is_honest_when_missing():
    payload = _financial_payload(None)
    assert payload["available"] is False
    assert "reason" in payload


def test_compact_finding_keeps_materiality_and_evidence():
    doc = {
        "_id": "abc",
        "type": "cash_stress",
        "severity": "high",
        "status": "new",
        "title": "Test",
        "summary": "Summary",
        "materiality": {"dependency_pct": 62.5},
        "evidence": [{"source": "test", "quote": "q"}],
    }
    payload = _compact_finding(doc)
    assert payload["id"] == "abc"
    assert payload["materiality"]["dependency_pct"] == 62.5
    assert payload["evidence"][0]["source"] == "test"


def test_tender_fin_compact_marks_financialfilings_source():
    payload = _fin_compact({
        "year": 2025,
        "source": "financialreports",
        "as_of": "2026-10-01",
        "statements": {
            "income": {"revenue": 1000, "net_income": 100},
            "balance": {"equity": 500},
        },
    })
    assert payload["source_label"] == "FinancialFilings.eu"
    assert payload["revenue"] == 1000
    assert payload["net_income"] == 100
