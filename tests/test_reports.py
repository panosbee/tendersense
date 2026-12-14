"""Tests for CPV report aggregation and Word output."""

from __future__ import annotations

from backend.core.reports.cases import (
    _consultation_amount,
    _consultation_deadline,
    _cpv_match,
    _keywords_match,
    _partition,
    _text_cpvs,
    _value_bucket,
)
from backend.core.reports.docx import build_category_docx


def test_cpv_prefix_match():
    assert _cpv_match(["72253200-5"], ["72"])
    assert _cpv_match(["72253200-5"], ["7225"])
    assert not _cpv_match(["48000000"], ["72"])


def test_value_bucket_keeps_missing_and_excludes_below_threshold():
    assert _value_bucket(None, 100000) == (None, "no_value")
    assert _value_bucket(99999, 100000) == (99999.0, "excluded")
    assert _value_bucket(100000, 100000) == (100000.0, "included")


def test_keywords_match_is_case_insensitive():
    matched = _keywords_match("Cloud και Cybersecurity έργο", ["cloud", "AI"])
    assert matched == ["cloud"]


def test_consultation_parses_cpv_and_amount():
    text = (
        "Πρόσκληση διαβούλευσης για προμήθεια (CPV: 35113420-9, "
        "35113200-1), ενδεικτικού προϋπολογισμού 523.760,00€. "
        "Η διαβούλευση διαρκεί 15 ημερολογιακές ημέρες."
    )
    codes = _text_cpvs(text)
    assert "35113420" in codes
    assert _cpv_match(codes, ["35"])
    assert _consultation_amount(text) == 523760.0
    from datetime import datetime, timezone
    deadline = _consultation_deadline(
        "Η διαβούλευση διαρκεί δεκαπέντε (15) ημέρες",
        datetime(2026, 10, 1, tzinfo=timezone.utc))
    assert deadline == "2026-10-16T00:00:00+00:00"


def test_word_report_is_a_docx_zip():
    report = {
        "profile": {
            "name": "Test category",
            "cpv_prefixes": ["72"],
            "keywords": ["cloud"],
            "min_value_eur": 100000,
        },
        "generated_at": "2026-10-26T12:00:00+00:00",
        "counts": {"tenders": 0, "ted": 0, "calls": 0, "no_value": 0},
        "sections": {
            "tenders": {"with_value": [], "no_value": []},
            "ted": {"with_value": [], "no_value": []},
            "calls": {"with_value": [], "no_value": []},
        },
    }
    data = build_category_docx(report)
    assert data[:2] == b"PK"
    assert len(data) > 1000


def test_partition_dedupes_same_case_from_multiple_sources():
    duplicate = {
        "title": "Προμήθεια υποδομών",
        "authority": "Δήμος Αθηναίων",
        "value_eur": 120000,
        "deadline": "2026-11-10T12:00:00+00:00",
    }
    out = _partition([duplicate, dict(duplicate)], 100000)
    assert len(out["with_value"]) == 1
