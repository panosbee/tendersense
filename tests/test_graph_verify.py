"""Tests for source-to-edge accuracy checks."""
from __future__ import annotations

from backend.core.graph.verify import verify_contract_edge, verify_label_row


def _edge():
    return {
        "src": "company:099356797",
        "dst": "authority:test authority",
        "source_id": "X1",
        "valid_from": "2024-08-28T00:00:00+00:00",
        "properties": {
            "adam": "X1", "value_eur": 5650.0,
            "cpvs": ["79950000-8"],
        },
    }


def _contract():
    return {
        "adam": "X1", "contract_signed_date": "2024-08-28T00:00:00+00:00",
        "organization_name": "TEST AUTHORITY",
        "total_cost_without_vat": 5650,
        "contractors": [{"vat_number": "099356797", "name": "TEST"}],
        "objects": [{"cpvs": ["79950000-8"]}],
    }


def test_contract_edge_exact():
    assert verify_contract_edge(_edge(), _contract()) == []


def test_contract_edge_detects_date_value_and_cpv():
    contract = _contract()
    contract["contract_signed_date"] = "2024-08-27T00:00:00+00:00"
    contract["total_cost_without_vat"] = 999
    contract["objects"] = [{"cpvs": ["30100000"]}]
    assert set(verify_contract_edge(_edge(), contract)) == {
        "signed_date", "value", "cpvs"}


def test_label_truth_positive_and_negative():
    pair = ("company:1", "authority:A")
    assert verify_label_row(
        {"src": pair[0], "dst": pair[1], "label": 1,
         "features": {"pair_recency_years": 1}}, {pair}, set()) == []
    assert verify_label_row(
        {"src": pair[0], "dst": pair[1], "label": 0,
         "features": {"pair_recency_years": 1}}, {pair}, set()) == [
        "negative_with_target_contract"]
