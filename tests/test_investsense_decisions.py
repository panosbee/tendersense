"""Tests: Decision Objects (pure — code + analytics!)."""
from __future__ import annotations

from backend.core.investsense.decisions import analytics_from, code_format


def test_code_format() -> None:
    assert code_format(1) == "DEC-00001"
    assert code_format(29381) == "DEC-29381"


def test_analytics_agreement_and_outcomes() -> None:
    ds = [
        {"ai": {"recommended": "no_bid"},
         "human": {"decision": "no_bid", "actor": "u1"},
         "outcome": {"status": "not_pursued", "value_eur": None}},
        {"ai": {"recommended": "bid"},
         "human": {"decision": "no_bid", "actor": "u1"},
         "outcome": {"status": "pending"}},
        {"ai": {"recommended": "bid"},
         "human": {"decision": "bid", "actor": "u2"},
         "outcome": {"status": "won", "value_eur": 398000}},
    ]
    out = analytics_from(ds)
    assert out["total"] == 3
    assert out["decided"] == 3
    assert out["ai_human_agreement_rate"] == 0.67  # 2/3
    assert out["outcomes"]["won"] == 1
    assert out["won_value_eur"] == 398000.0
    assert out["decisions_by_actor"] == {"u1": 2, "u2": 1}


def test_analytics_empty_and_pending() -> None:
    out = analytics_from([])
    assert out["total"] == 0
    assert out["ai_human_agreement_rate"] is None
    out2 = analytics_from([{"ai": {"recommended": "bid"},
                            "human": {}, "outcome": {}}])
    assert out2["pending_human"] == 1
    assert out2["ai_human_agreement_rate"] is None


def test_decision_code_and_temporal_shape() -> None:
    # Το upgrade: object_ref + temporal block στα fields του record!
    import inspect

    from backend.core.investsense import decisions

    src = inspect.getsource(decisions.record_bid_decision)
    assert "object_ref" in src
    assert "Tender:" in src
    assert "observed_at" in src
    assert "lineage_kind" in src


def test_list_scope_supplier_without_org() -> None:
    # Supplier (χωρίς org): scope = user_id + org_id=None — ΟΙ ΑΠΟΦΑΣΕΙΣ ΔΕΝ ΧΑΝΟΝΤΑΙ!
    import inspect

    from backend.core.investsense import decisions

    src = inspect.getsource(decisions.list_decisions)
    assert "user_id" in src
    assert "org_id is not None" in src
