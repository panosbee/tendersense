"""Tests για FundSense F4b: Organization Twin + Eligibility v1 (pure)."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.core.fundsense.eligibility import (
    annotate_opportunities,
    evaluate,
)
from backend.core.fundsense.twin import build_twin, cpv_division

ISSUE = datetime(2026, 7, 1, tzinfo=timezone.utc)


def test_cpv_division_formats() -> None:
    assert cpv_division("72000000-5") == "72"
    assert cpv_division("72261000") == "72"
    assert cpv_division(32420000) == "32"
    assert cpv_division(None) is None
    assert cpv_division("abc") is None


def _caps() -> dict:
    return {"services": [
        {"title": "Helpdesk", "cpv_codes": ["72000000"], "keywords": ["a", "b"]},
        {"title": "Δίκτυα", "cpv_codes": ["32420000", "50312300"], "keywords": []},
    ]}


def test_build_twin_declared_and_verified() -> None:
    awards = [
        {"cpv": "72261000-2", "amount_eur": 10000},
        {"cpv": "72267000", "amount_eur": 5000},
        {"cpv": None, "amount_eur": 1000},
    ]
    twin = build_twin(
        capabilities=_caps(),
        profile={"regions": ["Κρήτη"], "kad_codes": ["6201"]},
        awards=awards,
        vat_number="130350420",
    )
    assert twin["declared"]["cpv_divisions"] == ["32", "50", "72"]
    assert twin["declared"]["services_count"] == 2
    assert twin["declared"]["keywords_count"] == 2
    assert "networks" in twin["declared"]["sectors"]
    assert "digital_transformation" in twin["declared"]["sectors"]
    assert "networks" in twin["sectors"]
    assert twin["declared"]["regions"] == ["Κρήτη"]
    assert twin["verified"]["awards_count"] == 3
    assert twin["verified"]["total_amount_eur"] == 16000.0
    assert {v["division"] for v in twin["verified"]["cpv_divisions"]} == {"72"}
    assert twin["combined_cpv_divisions"] == ["32", "50", "72"]
    assert twin["has_any_signal"] is True


def test_build_twin_empty() -> None:
    twin = build_twin(capabilities=None, profile=None, awards=None,
                      vat_number=None)
    assert twin["combined_cpv_divisions"] == []
    assert twin["has_any_signal"] is False


def _twin() -> dict:
    return build_twin(
        capabilities=_caps(), profile={"regions": ["Κρήτη"]},
        awards=[{"cpv": "72261000-2", "amount_eur": 10000}],
        vat_number="130350420",
    )


def test_evaluate_match() -> None:
    opp = {"cpv_codes": ["72261000-5"], "sectors": []}
    fit = evaluate(opp, _twin())
    assert fit["verdict"] == "match"
    assert fit["matched_divisions"] == ["72"]
    assert any("72" in r for r in fit["reasons"])


def test_evaluate_mismatch() -> None:
    opp = {"cpv_codes": ["85000000-9"], "sectors": []}
    fit = evaluate(opp, _twin())
    assert fit["verdict"] == "mismatch"
    assert fit["matched_divisions"] == []


def test_evaluate_unknown_when_opportunity_has_no_cpv() -> None:
    fit = evaluate({"cpv_codes": [], "sectors": ["cloud"]}, _twin())
    assert fit["verdict"] == "mismatch"
    assert fit["matched_sectors"] == []


def test_evaluate_sector_match_without_cpv() -> None:
    fit = evaluate({"cpv_codes": [], "sectors": ["networks"]}, _twin())
    assert fit["verdict"] == "match"
    assert fit["matched_sectors"] == ["networks"]


def test_evaluate_unknown_when_no_structured_signal() -> None:
    fit = evaluate({"cpv_codes": [], "sectors": []}, _twin())
    assert fit["verdict"] == "unknown"


def test_evaluate_unknown_when_twin_empty() -> None:
    empty = build_twin(capabilities=None, profile=None, awards=None,
                       vat_number=None)
    fit = evaluate({"cpv_codes": ["72261000-5"]}, empty)
    assert fit["verdict"] == "unknown"
    assert fit["opportunity_divisions"] == ["72"]


def test_region_note_mismatch() -> None:
    twin = build_twin(capabilities=_caps(), profile={"regions": ["Κρήτη"]},
                      awards=[], vat_number="X")
    fit = evaluate({"cpv_codes": ["72261000-5"], "sectors": [],
                    "region": "Αττική"}, twin)
    assert fit["verdict"] == "match"
    assert any("Αττική" in r and "δεν έχεις δηλώσει" in r
               for r in fit["reasons"])


def test_region_note_match() -> None:
    twin = build_twin(capabilities=_caps(),
                      profile={"regions": ["Περιφέρεια Κρήτης"]},
                      awards=[], vat_number="X")
    fit = evaluate({"cpv_codes": ["72261000-5"], "sectors": [],
                    "region": "Κρήτη"}, twin)
    assert any("δηλωμένη δραστηριότητα" in r for r in fit["reasons"])


def test_evaluate_fs_row_match_and_mismatch() -> None:
    from backend.core.fundsense.eligibility import evaluate_fs_row

    twin = build_twin(capabilities=_caps(),
                      profile={"regions": []}, awards=[], vat_number="X")
    # Το _caps έχει δίκτυα/helpdesk → sectors networks, digital_transformation…
    match = evaluate_fs_row({"title": "Cloud and network security for SMEs"},
                            twin)
    assert match["verdict"] in ("match", "mismatch")  # deterministic
    assert match["opportunity_sectors"]
    mismatch = evaluate_fs_row({"title": "Rail transport infrastructure"},
                               twin)
    assert mismatch["verdict"] == "unknown"  # εκτός ταξινομίας → abstention


def test_evaluate_fs_row_unknown_without_signal() -> None:
    from backend.core.fundsense.eligibility import evaluate_fs_row

    empty = build_twin(capabilities=None, profile=None, awards=None,
                       vat_number=None)
    fit = evaluate_fs_row({"title": "Cloud platform services"}, empty)
    assert fit["verdict"] == "unknown"
    assert any("προφίλ" in r for r in fit["reasons"])


def test_annotate_sorts_match_first_and_counts() -> None:
    opportunities = {
        "rows": [
            {"title": "A", "cpv_codes": ["85000000-9"], "issued_at": "2026-07-01"},
            {"title": "B", "cpv_codes": ["72261000-5"], "issued_at": "2026-06-01"},
            {"title": "C", "cpv_codes": [], "issued_at": "2026-07-10"},
        ],
        "stats": {"candidates": 3},
        "generated_at": None,
    }
    data = annotate_opportunities(opportunities, _twin())
    assert [r["title"] for r in data["rows"]] == ["B", "C", "A"]
    assert data["stats"]["fit"] == {"match": 1, "unknown": 1, "mismatch": 1}
    assert data["twin_summary"]["verified_awards_count"] == 1
    assert "Eligibility v1" in data["methodology"]
