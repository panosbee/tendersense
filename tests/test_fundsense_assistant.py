"""Tests για FundSense Evidence Assistant (pure helpers)."""
from __future__ import annotations

from backend.core.fundsense.assistant import (
    abstain,
    build_context,
    build_prompt,
    cache_key,
    citations_of,
    limit_message,
)


def test_build_context_numbered() -> None:
    rows = [{
        "title": "Call A", "program": "Horizon", "deadline": "2026-11-01",
        "budget_eur": 1000000, "url": "https://x", "source": "eu_ft",
        "status": "open",
    }]
    ctx = build_context(rows)
    assert ctx.startswith("[1] Call A")
    assert "προθεσμία: 2026-11-01" in ctx
    assert "1,000,000€" in ctx
    assert "https://x" in ctx


def test_build_prompt_contains_question_and_records() -> None:
    rows = [{"title": "A"}]
    prompt_el = build_prompt("τι παίζει;", rows, "el")
    assert "ΕΓΓΡΑΦΕΙΣ" in prompt_el
    assert "τι παίζει;" in prompt_el
    prompt_en = build_prompt("what?", rows, "en")
    assert "RECORDS" in prompt_en
    assert "QUESTION: what?" in prompt_en


def test_citations_of_limits_and_fields() -> None:
    rows = [{"title": f"t{i}", "source_id": str(i)} for i in range(12)]
    cites = citations_of(rows)
    assert len(cites) == 8
    assert cites[0]["n"] == 1
    assert cites[0]["source_id"] == "0"


def test_abstain_shape() -> None:
    answer = abstain("el")
    assert answer["abstained"] is True
    assert answer["citations"] == []
    assert "απόδειξη" in answer["answer"]
    answer_en = abstain("en")
    assert "evidence" in answer_en["answer"].lower()


def test_build_prompt_includes_web_evidence() -> None:
    rows = [{"title": "Local record", "source_id": "1"}]
    web_rows = [{"title": "Web page", "url": "https://w/1",
                 "snippet": "snippet text"}]
    prompt_el = build_prompt("ερώτηση;", rows, "el", web_rows=web_rows)
    assert "[W1] Web page" in prompt_el
    assert "εκτός corpus" in prompt_el
    prompt_en = build_prompt("question?", rows, "en", web_rows=web_rows)
    assert "WEB RESULTS" in prompt_en
    assert "[W1]" in prompt_en
    no_web = build_prompt("question?", rows, "en")
    assert "WEB RESULTS" not in no_web


def test_cache_key_stable_and_sensitive() -> None:
    a = cache_key("Τι παίζει;", "opportunities", "el", False)
    b = cache_key("τι  παίζει;", "opportunities", "el", False)
    assert a == b  # whitespace/case-insensitive
    assert a != cache_key("Τι παίζει;", "funded", "el", False)
    assert a != cache_key("Τι παίζει;", "opportunities", "en", False)
    assert a != cache_key("Τι παίζει;", "opportunities", "el", True)
    assert len(a) == 32


def test_limit_message_languages() -> None:
    assert "όριο" in limit_message("el")
    assert "limit" in limit_message("en")
