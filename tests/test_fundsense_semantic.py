"""Tests για FundSense semantic layer (pure helpers)."""
from __future__ import annotations

from backend.core.fundsense.semantic import (
    funded_text,
    opportunity_text,
    point_id,
    result_rows,
    summarize_budget,
)


def test_opportunity_text_includes_fields() -> None:
    doc = {
        "title": "AI call", "program": "Horizon", "topic": "T1",
        "summary": "summary text", "keywords": ["ml", "ai"],
    }
    text = opportunity_text(doc)
    for part in ("AI call", "Horizon", "T1", "summary text", "ml", "ai"):
        assert part in text


def test_funded_text_includes_fields() -> None:
    doc = {"title": "Project X", "acronym": "PX",
           "summary": "desc", "keywords": ["quantum"]}
    text = funded_text(doc)
    assert "Project X" in text and "PX" in text
    assert "quantum" in text


def test_point_id() -> None:
    assert point_id("opportunity", "123") == "opportunity:123"
    assert point_id("funded", "800130") == "funded:800130"


def test_result_rows_scores_and_limit() -> None:
    metas = [{"source_id": "a"}, {"source_id": "b"}, {"source_id": "c"}]
    dists = [0.1, 0.2, 0.3]
    docs = {
        "a": {"title": "A"}, "b": {"title": "B"}, "c": {"title": "C"},
    }

    def row_fn(doc):
        return {"title": doc["title"]}

    rows = result_rows(metas, dists, docs, row_fn=row_fn, limit=2)
    assert [r["title"] for r in rows] == ["A", "B"]
    assert rows[0]["score"] == 0.9
    assert rows[0]["source_id"] == "a"


def test_result_rows_skips_missing_docs() -> None:
    rows = result_rows([{"source_id": "x"}], [0.0], {},
                       row_fn=lambda d: {}, limit=5)
    assert rows == []


def test_summarize_budget_statistics() -> None:
    summary = summarize_budget([100, 200, 300, 400, 500])
    assert summary["n"] == 5
    assert summary["p25"] == 200.0
    assert summary["median"] == 300.0
    assert summary["p75"] == 400.0
    assert summary["min"] == 100.0
    assert summary["max"] == 500.0


def test_summarize_budget_filters_and_empty() -> None:
    assert summarize_budget([]) == {"n": 0}
    assert summarize_budget([0, None, -5]) == {"n": 0}
    summary = summarize_budget([10, 20])
    assert summary["n"] == 2
    assert summary["median"] == 15.0
