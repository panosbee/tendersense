"""FinancialFilings normalization tests (no network)."""
from __future__ import annotations

from backend.core.investsense import financial_filings as ff


def _period():
    return {
        "fiscal_year": 2025,
        "fiscal_period": "FY",
        "period_end_date": "2025-12-31",
        "statements": [
            {"statement_type": "IS", "source_filing": {
                "id": 1, "filing_type": "10-K-ESEF",
                "release_datetime": "2026-04-28T14:35:00+00:00",
                "viewer_url": "https://example.test/filing"},
             "line_items": [
                 {"code": "revenue", "value": "1000"},
                 {"code": "gross_profit", "value": "300"},
                 {"code": "ebit", "value": "100"},
                 {"code": "net_income_loss", "value": "50"},
             ]},
            {"statement_type": "BS", "line_items": [
                {"code": "total_assets", "value": "2000"},
                {"code": "total_current_assets", "value": "800"},
                {"code": "total_current_liabilities", "value": "400"},
                {"code": "total_equity", "value": "600"},
                {"code": "total_debt_bs", "value": "700"},
            ]},
            {"statement_type": "CFS", "line_items": [
                {"code": "cash_from_operations", "value": "120"},
            ]},
        ],
    }


def test_normalize_period_maps_standard_statements():
    out = ff.normalize_period(_period(), {"name": "TEST SA", "id": 1,
                                         "isin": "GRS000000001"})
    assert out["year"] == 2025
    assert out["statements"]["income"]["revenue"] == 1000
    assert out["statements"]["income"]["ebit"] == 100
    assert out["statements"]["balance"]["total_assets"] == 2000
    assert out["statements"]["cashflow"]["operating_cf"] == 120
    assert out["source_url"] == "https://example.test/filing"
    assert out["source_filing_type"] == "10-K-ESEF"


def test_best_period_prefers_latest_end_date():
    older = {**_period(), "fiscal_year": 2024,
             "period_end_date": "2024-12-31"}
    latest = _period()
    assert ff._best_period([older, latest])["fiscal_year"] == 2025


def test_listed_map_contains_space_hellas():
    listed = ff._listed_map()
    row = listed.get("094149709")
    assert row is not None
    assert row["isin"] == "GRS402003008"
