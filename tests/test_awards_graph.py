"""Tests: 🧩 Data moat — awards → γράφος (pure assembly)."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.core.market_graph.build import assemble_award_company_docs

NOW = datetime(2026, 10, 18, tzinfo=timezone.utc)


def test_award_docs_only_new_vats():
    agg = {
        "111111111": {"name": "ΥΠΑΡΧΟΥΣΑ", "n_awards": 3,
                      "awards_eur": 100.0},
        "222222222": {"name": "ΝΕΑ ΑΕ", "n_awards": 5,
                      "awards_eur": 250.5},
    }
    docs = assemble_award_company_docs(agg, {"111111111"}, now=NOW)
    assert len(docs) == 1
    d = docs[0]
    assert d["vat"] == "222222222"
    assert d["name"] == "ΝΕΑ ΑΕ"
    assert d["source"] == "diavgeia_awards"
    assert d["n_contracts"] == 0
    assert d["total_eur"] == 0.0
    assert d["n_awards"] == 5
    assert d["awards_eur"] == 250.5


def test_award_docs_require_name_and_valid_vat():
    agg = {
        "333333333": {"name": "", "n_awards": 1, "awards_eur": 5.0},
        "444444444": {"name": "OK", "n_awards": 1, "awards_eur": 5.0},
    }
    docs = assemble_award_company_docs(agg, set(), now=NOW)
    assert [d["vat"] for d in docs] == ["444444444"]


def test_award_docs_zero_awards_not_lost():
    agg = {"555555555": {"name": "Z", "n_awards": 2, "awards_eur": 0.0}}
    docs = assemble_award_company_docs(agg, set(), now=NOW)
    assert docs and docs[0]["awards_eur"] == 0.0
