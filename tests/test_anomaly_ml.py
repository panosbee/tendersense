"""Tests: anomaly detection — pure flags (explainable, χωρίς DB)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.ml.anomaly import flags_for, is_direct_award


def _contract(**kw) -> dict:
    base = {
        "contract_budget": 100000,
        "total_cost_without_vat": 85000,
        "procedure_type": ["6", "Απευθείας ανάθεση (αρ.118/αρ. 328)"],
        "submission_date": datetime(2024, 5, 1, tzinfo=timezone.utc),
        "contract_signed_date": datetime(2024, 6, 1, tzinfo=timezone.utc),
    }
    base.update(kw)
    return base


def test_is_direct_award() -> None:
    assert is_direct_award(["6", "Απευθείας ανάθεση (αρ.118/αρ. 328)"])
    assert is_direct_award(["Ανοικτός διαγωνισμός"]) is False
    assert is_direct_award(None) is False


def test_near_limit_flag() -> None:
    c = _contract(contract_budget=59000, total_cost_without_vat=58000)
    codes = [f["code"] for f in flags_for(c)]
    assert "just_below_limit" in codes
    # εκτός ζώνης (μισό όριο) → ΟΧΙ flag
    c2 = _contract(contract_budget=30000, total_cost_without_vat=28000)
    assert "just_below_limit" not in [f["code"] for f in flags_for(c2)]


def test_zero_and_extreme_discount() -> None:
    # near-zero ΜΟΝΟ σε ανταγωνιστική διαδικασία:
    c = _contract(total_cost_without_vat=100000,  # 0%
                  procedure_type=["Ανοικτός διαγωνισμός"])
    assert "near_zero_discount" in [f["code"] for f in flags_for(c)]
    # Σε απευθείας ανάθεση το 0% = ΑΝΑΜΕΝΟΜΕΝΟ → όχι flag:
    c_direct = _contract(total_cost_without_vat=100000)
    assert "near_zero_discount" not in [f["code"] for f in flags_for(c_direct)]
    # extreme σε κάθε περίπτωση:
    c2 = _contract(total_cost_without_vat=10000)  # 90%
    assert "extreme_discount" in [f["code"] for f in flags_for(c2)]


def test_fast_award() -> None:
    sub = datetime(2024, 5, 1, tzinfo=timezone.utc)
    # Ανταγωνιστική + 1 μέρα = ύποπτο:
    c = _contract(submission_date=sub,
                  contract_signed_date=sub + timedelta(days=1),
                  procedure_type=["Ανοικτός διαγωνισμός"])
    assert "fast_award" in [f["code"] for f in flags_for(c)]
    # Απευθείας + 1 μέρα = σύνηθες → όχι flag:
    c2 = _contract(submission_date=sub,
                   contract_signed_date=sub + timedelta(days=1))
    assert "fast_award" not in [f["code"] for f in flags_for(c2)]


def test_normal_contract_no_flags() -> None:
    c = _contract(contract_budget=500000, total_cost_without_vat=420000,
                  procedure_type=["Ανοικτός διαγωνισμός"])
    assert flags_for(c) == []
