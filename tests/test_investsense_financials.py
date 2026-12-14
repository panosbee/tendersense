"""Tests: Financial Statement Intelligence — deterministic core (V2 §15)."""
from __future__ import annotations

from backend.core.investsense import financials as F


def test_find_financial_decisions_filters_and_sorts() -> None:
    docs = {"decision": [
        {"summary": "Ισολογισμός Χρήσης 2023", "decisionSubject": "",
         "assemblyDecisionUrl": "u2023", "dateAnnounced": "2024-01-01"},
        {"summary": "Τροποποίηση καταστατικού", "decisionSubject": "",
         "assemblyDecisionUrl": "unrelated"},
        {"summary": "οικονομικές καταστάσεις χρήση 01/01/2025 έως 31/12/2025",
         "decisionSubject": "", "assemblyDecisionUrl": "u2025",
         "dateAnnounced": "2026-09-24"},
        {"summary": "Ισολογισμός 2019", "decisionSubject": "",
         "assemblyDecisionUrl": None},  # χωρίς url → skip
    ]}
    out = F.find_financial_decisions(docs)
    assert [d["url"] for d in out] == ["u2025", "u2023"]
    assert out[0]["year"] == 2025
    assert out[1]["year"] == 2023


def test_normalize_scale_thousands_to_eur() -> None:
    st = F.normalize_statements({
        "is_financial": True, "year": 2025, "scale": "thousands",
        "income": {"revenue": 1000.0, "ebitda": 200},
        "balance": {"cash": 50, "total_debt": None},
        "cashflow": {},
    })
    assert st["income"]["revenue"] == 1_000_000.0
    assert st["income"]["ebitda"] == 200_000.0
    assert st["balance"]["cash"] == 50_000.0
    assert st["balance"]["total_debt"] is None
    assert st["year"] == 2025


def test_normalize_eur_unchanged() -> None:
    st = F.normalize_statements({
        "is_financial": True, "year": 2025, "scale": "EUR",
        "income": {"revenue": 1_234_567.0}})
    assert st["income"]["revenue"] == 1_234_567.0


def test_num_parsing() -> None:
    assert F._num("1.234.567,89") == 1234567.89
    assert F._num("€ 2.000.000") == 2000000.0
    assert F._num(None) is None
    assert F._num("abc") is None
    assert F._num(True) is None


def test_compute_ratios_core() -> None:
    st = {
        "income": {"revenue": 10_000_000.0, "gross_profit": 3_000_000.0,
                   "ebitda": 2_000_000.0, "ebit": 1_500_000.0,
                   "net_income": 800_000.0, "interest_expense": 300_000.0},
        "balance": {"total_assets": 20_000_000.0, "current_assets": 4_000_000.0,
                    "current_liabilities": 2_000_000.0, "inventory": 500_000.0,
                    "receivables": 3_000_000.0, "cash": 1_000_000.0,
                    "equity": 8_000_000.0, "total_debt": 6_000_000.0},
        "cashflow": {"operating_cf": 1_200_000.0, "capex": 700_000.0},
    }
    out = F.compute_ratios(st)
    r = out["ratios"]
    assert r["gross_margin"]["value"] == 0.3
    assert r["ebitda_margin"]["value"] == 0.2
    assert r["net_margin"]["value"] == 0.08
    assert r["current_ratio"]["value"] == 2.0
    assert r["working_capital"]["value"] == 2_000_000.0
    assert r["net_debt"]["value"] == 5_000_000.0
    assert r["net_debt_ebitda"]["value"] == 2.5
    assert r["debt_equity"]["value"] == 0.75
    assert r["interest_coverage"]["value"] == 5.0
    assert r["roe"]["value"] == 0.1
    assert r["roa"]["value"] == 0.04
    assert r["free_cash_flow"]["value"] == 500_000.0
    assert r["receivable_days"]["value"] == 109.5
    # formula+version σε ΚΑΘΕ ratio (§15!)
    for name, item in r.items():
        assert item["formula"] == F.FORMULAS[name]
        assert item["formula_version"] == F.FORMULA_VERSION
    assert out["missing"] == []
    assert out["computed"] == len(F.FORMULAS)


def test_compute_ratios_abstains_on_missing() -> None:
    out = F.compute_ratios({"income": {"revenue": 100.0}, "balance": {},
                            "cashflow": {}})
    assert out["computed"] == 0
    assert "net_debt_ebitda" in out["missing"]


def test_compute_ratios_no_zero_division() -> None:
    out = F.compute_ratios({
        "income": {"revenue": 100.0, "ebitda": 0.0, "net_income": 10.0},
        "balance": {"equity": 0.0, "total_debt": 5.0, "cash": 1.0},
        "cashflow": {}})
    assert "ebitda_margin" in out["ratios"]  # 0/100 = 0 ok!
    assert "net_debt_ebitda" not in out["ratios"]  # /0 → abstain
    assert "debt_equity" not in out["ratios"]  # /0 → abstain
    assert "roe" not in out["ratios"]
