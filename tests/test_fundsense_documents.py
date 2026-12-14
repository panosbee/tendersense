"""Tests για FundSense Call Brief / Document Intelligence (pure)."""
from __future__ import annotations

from backend.core.fundsense.documents import (
    build_call_brief,
    build_deep_prompt,
    clean_deep,
    clean_text,
    has_extracts,
    is_document_url,
    topic_window,
)


def test_clean_text_strips_html() -> None:
    text = clean_text("<p>Hello<br>world</p><b>bold</b> &amp; more")
    assert "Hello" in text and "world" in text
    assert "<" not in text and "&amp;" not in text


def test_clean_text_strips_metadata_artifacts() -> None:
    assert clean_text('"> Conditions here') == "Conditions here"
    assert clean_text("'> Second line").startswith("Second")
    assert clean_text("\n\" > Third") .startswith("Third")


def test_build_call_brief_extracts_only_source_fields() -> None:
    opportunity = {
        "source_id": "HORIZON-X-1", "title": "Call title",
        "deadline": None, "program": "Horizon Europe",
        "source_url": "https://portal/x",
        "raw": {
            "specificObjective": "<p>Obj text</p>",
            "destinationDescription": "Dest text",
            "topicConditions": ["Cond A", "Cond B"],
            "keywords": ["ai", "health"],
            "esST_URL": "https://docs/wp.pdf",
            "esST_FileName": "wp.pdf",
            "esST_checksum": "abcdef1234567890",
            "callTitle": "MOBILITY",
        },
    }
    brief = build_call_brief(opportunity)
    keys = [e["key"] for e in brief["extracts"]]
    assert keys == ["objective", "destination", "conditions"]
    assert brief["extracts"][0]["text"] == "Obj text"
    assert brief["documents"][0]["url"] == "https://docs/wp.pdf"
    assert brief["documents"][0]["checksum"] == "abcdef1234567890"
    assert brief["keywords"] == ["ai", "health"]
    assert has_extracts(brief) is True


def test_build_call_brief_empty_raw_is_honest() -> None:
    brief = build_call_brief({"source_id": "X", "title": "T"})
    assert brief["extracts"] == []
    assert brief["documents"] == []
    assert has_extracts(brief) is False
    assert "καμία ερμηνεία" in brief["note"].lower() or \
        "καμία ερμηνεία/σύνοψη" in brief["note"]


def test_is_document_url() -> None:
    assert is_document_url("https://x/wp.pdf") is True
    assert is_document_url("https://x/wp.pdf?download=1") is True
    assert is_document_url("https://x/wp.docx") is True
    assert is_document_url("https://x/topic-details/ABC") is False
    assert is_document_url("") is False


def test_build_deep_prompt_contains_keys_and_text() -> None:
    prompt = build_deep_prompt("Call X", "Το κείμενο του εγγράφου",
                               "el")
    assert "Call X" in prompt
    assert "Το κείμενο του εγγράφου" in prompt
    for key in ("eligibility", "budget", "evaluation", "deadlines"):
        assert key in prompt


def test_clean_deep_limits_and_filters() -> None:
    data = {
        "eligibility": [
            {"item": "SMEs", "quote": "small and medium"},
            {"item": "  ", "quote": ""},
            "not-a-dict",
        ] + [{"item": f"x{i}"} for i in range(20)],
        "budget": [{"item": "Lump sum", "amount": "€5M",
                    "quote": "lump sum of EUR 5 million"}],
        "evaluation": None,
        "deadlines": [],
    }
    cleaned = clean_deep(data)
    assert len(cleaned["eligibility"]) == 12
    assert cleaned["eligibility"][0]["item"] == "SMEs"
    assert cleaned["budget"][0]["amount"] == "€5M"
    assert cleaned["evaluation"] == []
    assert clean_deep("bad")["deadlines"] == []


def test_brief_prefers_call_documents() -> None:
    opportunity = {
        "source_id": "HORIZON-X-1", "title": "Call titre",
        "raw": {
            "esST_URL": "https://portal/topic-details/HORIZON-X-1",
            "call_documents": [
                {"url": "https://docs/wp-4-health.pdf",
                 "name": "wp-4-health.pdf", "kind": "work_programme"},
                {"url": "https://docs/guide.pdf",
                 "name": "guide.pdf", "kind": "programme_guide"},
            ],
        },
    }
    brief = build_call_brief(opportunity)
    assert len(brief["documents"]) == 2
    assert brief["documents"][0]["kind"] == "work_programme"
    assert brief["documents"][0]["url"].endswith("wp-4-health.pdf")


def test_topic_window_localizes_large_pdf_text() -> None:
    text = ("ΓΕΝΙΚΟ ΕΙΣΑΓΩΓΙΚΟ ΚΕΙΜΕΝΟ " * 300
            + "HORIZON-HLTH-2027-03-TOOL-08 "
            + "Ειδικές συνθήκες του topic " + "x" * 20000)
    window = topic_window(text, ["HORIZON-HLTH-2027-03-TOOL-08"])
    assert window is not None
    assert "HORIZON-HLTH-2027-03-TOOL-08" in window
    assert "Ειδικές συνθήκες" in window
    assert len(window) <= 12000
    assert topic_window(text, ["ΑΝΥΠΑΡΚΤΟ-XYZ"]) is None


def test_topic_window_prefers_section_over_toc() -> None:
    toc = ("Table of contents: HORIZON-HLTH-2027-03-TOOL-08 ... page 42 " * 5)
    section = ("HORIZON-HLTH-2027-03-TOOL-08 Expected outcome: predictive "
               "models. Scope: toxicology. Specific conditions: indicative "
               "budget EUR 6 million." + "y" * 3000)
    text = toc + "z" * 20000 + section
    window = topic_window(text, ["HORIZON-HLTH-2027-03-TOOL-08"])
    assert window is not None
    assert "Expected outcome" in window
    assert "indicative budget" in window
