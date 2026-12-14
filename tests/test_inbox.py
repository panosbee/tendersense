"""Tests: 📥 Inbox — parse ανάλυσης + extract + folds/roots."""
from __future__ import annotations

from backend.core import inbox as ib


def test_fold_and_tokens():
    assert ib._fold("Διακήρυξη: ΥΠΗΡΕΣΙΕΣ!") == "διακηρυξη υπηρεσιεσ"
    toks = ib._tokens("παροχή υπηρεσιών πληροφορικής")
    assert "υπηρεσιων" in toks and "παροχη" in toks


def test_roots():
    assert ib._roots(["72000000", "30200000-1", "abc"]) == {"72", "30"}


def test_parse_analysis_valid():
    raw = ('{"title": "Υπηρεσίες cloud", "authority": "Δήμος Αθηναίων", '
           '"deadline": "2026-11-30", "budget_eur": "120000", '
           '"cpv_codes": ["72000000"], "summary": "Σύνοψη.", '
           '"requirements": ["ISO 27001"], '
           '"documents_required": ["Εγγύηση"], '
           '"evidence_quote": "…"}')
    a = ib.parse_analysis(raw)
    assert a["title"] == "Υπηρεσίες cloud"
    assert a["budget_eur"] == 120000.0
    assert a["cpv_codes"] == ["72000000"]
    assert a["requirements"] == ["ISO 27001"]


def test_parse_analysis_garbage():
    a = ib.parse_analysis("not json at all")
    assert a["title"] is None
    assert a["cpv_codes"] == []
    assert a["budget_eur"] is None


def test_parse_analysis_wrapped_json():
    raw = 'Here is the JSON:\n{"title": "X", "budget_eur": 5}\nThanks'
    a = ib.parse_analysis(raw)
    assert a["title"] == "X"
    assert a["budget_eur"] == 5.0


def test_extract_text_txt_and_unsupported():
    text, pages, method = ib.extract_text("Δοκιμή".encode(), "a.txt")
    assert text == "Δοκιμή" and method == "text"
    text2, _, method2 = ib.extract_text(b"\x00\x01binary", "a.bin")
    assert text2 == "" and method2 == "unsupported"


def test_prompt_truncation():
    long = "α" * (ib.MAX_LLM_CHARS + 100)
    out = ib.analyze_text_for_prompt(long)
    assert len(out) > ib.MAX_LLM_CHARS
    assert "ΠΕΡΙΣΣΟΤΕΡΕΣ ΣΕΛΙΔΕΣ" in out
