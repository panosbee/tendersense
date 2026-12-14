"""Tests για Company BI Phase 2 (AFM join) — pure helpers."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.core.company_bi.awards import (
    aggregate_own,
    cpv_prefix,
    discount_value,
    market_context,
    percentile,
)


def test_cpv_prefix() -> None:
    assert cpv_prefix("79950000-8") == "79950"
    assert cpv_prefix("72267000") == "72267"
    assert cpv_prefix(None) is None
    assert cpv_prefix("abc") is None


def test_discount_value_edges() -> None:
    assert discount_value(1000, 800) == 0.2
    assert discount_value(1000, 1000) == 0.0
    assert discount_value(1000, 0) is None
    assert discount_value(0, 800) is None
    assert discount_value(None, 800) is None
    assert discount_value(100, 150) is None  # > budget → invalid


def test_percentile() -> None:
    values = [0.1, 0.2, 0.3, 0.4, 0.5]
    assert percentile(values, 0.5) == 0.3
    assert percentile(values, 0.25) == 0.2
    assert percentile(values, 1.0) == 0.5
    assert percentile([], 0.5) is None
    assert percentile([0.42], 0.9) == 0.42


def test_aggregate_own() -> None:
    docs = [
        {"contract_budget": 800, "budget": 1000,
         "contract_signed_date": datetime(2026, 5, 1, tzinfo=timezone.utc),
         "organization_name": "ΔΗΜΟΣ Α", "objects": [{"cpvs": ["72267000", "72267000"]}]},
        {"contract_budget": 900, "budget": 1000,
         "contract_signed_date": datetime(2025, 3, 1, tzinfo=timezone.utc),
         "organization_name": "ΔΗΜΟΣ Α", "objects": [{"cpvs": ["30200000"]}]},
        {"total_cost_without_vat": 500,
         "contract_signed_date": datetime(2026, 1, 1, tzinfo=timezone.utc),
         "organization_name": "ΔΗΜΟΣ Β", "objects": [{"cpvs": ["48000000"]}]},
    ]
    stats = aggregate_own(docs)
    assert stats["total_contracts"] == 3
    assert stats["total_value_eur"] == 2200
    assert stats["by_year"] == [
        {"year": 2025, "count": 1, "value_eur": 900},
        {"year": 2026, "count": 2, "value_eur": 1300},
    ]
    assert stats["top_authorities"][0]["name"] == "ΔΗΜΟΣ Α"
    assert stats["top_authorities"][0]["contracts"] == 2
    assert stats["own_discount_avg"] == 0.15
    assert {"prefix": "72267", "contracts": 1} in stats["top_cpvs"]
    # dedupe του ίδιου CPV μέσα στην ίδια σύμβαση
    assert stats["top_cpvs"][0]["contracts"] == 1


def test_market_context_shares_and_excludes_own_vat() -> None:
    docs = [
        {"budget": 1000, "contract_budget": 800},
        {"budget": 1000, "contract_budget": 900},
        {"budget": 1000, "contract_budget": 750},
        {"budget": 1000, "contract_budget": 950},
    ]
    rows = [
        {"vat": "111", "name": "ΕΜΑΣ", "contracts": 10, "value_eur": 500},
        {"vat": "222", "name": "ΑΝΤΑΓΩΝΙΣΤΗΣ", "contracts": 5, "value_eur": 300},
    ]
    ctx = market_context(docs, rows, own_vat="111")
    assert ctx["market_discount_sample"] == 4
    assert ctx["market_p25"] is not None
    assert len(ctx["competitors"]) == 1
    assert ctx["competitors"][0]["name"] == "ΑΝΤΑΓΩΝΙΣΤΗΣ"
    # share = αξία / ΣΥΝΟΛΙΚΗ αγορά του δείγματος (μαζί με τη δική μας)
    assert ctx["competitors"][0]["share"] == round(300 / 800, 3)
