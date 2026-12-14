"""Buyer-level trade-credit limits — pure helpers."""
from __future__ import annotations

from backend.core.investsense.trade_limits import buyer_key, enrich_buyers


def test_buyer_key_precedence() -> None:
    assert buyer_key({"afm": "094265075", "company_key": "byte"}) == "afm:094265075"
    assert buyer_key({"company_key": "byte", "name": "BYTE"}) == "key:byte"
    assert buyer_key({"name": "BYTE"}) == "name:byte"


def test_enrich_limits_statuses() -> None:
    buyers = [
        {"name": "A", "afm": "111111111", "balance_eur": 95},
        {"name": "B", "afm": "222222222", "balance_eur": 20},
        {"name": "C", "afm": "333333333", "balance_eur": 5},
    ]
    limits = {
        "afm:111111111": {"id": "l1", "limit_eur": 100, "warning_pct": 80},
        "afm:222222222": {"id": "l2", "limit_eur": 10, "warning_pct": 80},
    }
    enrich_buyers(buyers, limits)
    assert buyers[0]["limit"]["status"] == "warning"
    assert buyers[0]["limit"]["utilization_pct"] == 95.0
    assert buyers[1]["limit"]["status"] == "breach"
    assert buyers[2]["limit"]["status"] == "no_limit"
