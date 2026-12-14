"""Tests για structured entities (amount/date από δομημένα πεδία)."""
from __future__ import annotations

from datetime import datetime

from scripts.ner_extract_worker import (
    _format_eur,
    _structured_entities,
    _to_float,
    _to_iso,
)


def test_format_eur_greek_style() -> None:
    assert _format_eur(432432.0) == "432.432,00 €"
    assert _format_eur(9805.5) == "9.805,50 €"


def test_to_float_positive_only() -> None:
    assert _to_float(432432) == 432432.0
    assert _to_float("16000.0") == 16000.0
    assert _to_float(0) is None
    assert _to_float(-5) is None
    assert _to_float(None) is None
    assert _to_float("abc") is None


def test_to_iso() -> None:
    assert _to_iso(datetime(2026, 10, 7, 8, 0)) == "2026-10-07"
    assert _to_iso("2026-10-07 08:00:00") == "2026-10-07"
    assert _to_iso("") is None
    assert _to_iso(None) is None


def test_tender_structured_entities() -> None:
    ents = _structured_entities("tender", {
        "estimated_value_eur": 432432.0, "deadline": datetime(2026, 10, 7)})
    labels = {e["label"]: e for e in ents}
    assert labels["amount"]["value"] == 432432.0
    assert labels["amount"]["score"] == 1.0
    assert labels["amount"]["source"] == "structured"
    assert labels["date"]["value"] == "2026-10-07"


def test_tender_skips_zero_and_missing() -> None:
    assert _structured_entities("tender", {}) == []
    assert _structured_entities("tender", {"estimated_value_eur": 0}) == []


def test_funding_and_ted_fields() -> None:
    funding = _structured_entities("funding", {
        "amount_eur": 100000, "issue_date": "2026-01-15"})
    assert {e["label"] for e in funding} == {"amount", "date"}
    ted = _structured_entities("ted", {"publication_date": "2026-02-01"})
    assert [e["label"] for e in ted] == ["date"]
