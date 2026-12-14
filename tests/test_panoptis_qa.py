"""Tests: Panoptis v2 RAG Q&A (pure)."""
from backend.core.knowledge.qa import (
    build_context,
    build_prompt,
    citation_numbers,
    select_hits,
)


def _hit(score, filename="doc.pdf", text="κείμενο"):
    return {"score": score, "filename": filename, "text": text}


def test_select_hits_threshold():
    hits = [_hit(0.8), _hit(0.1), _hit(0.45)]
    out = select_hits(hits)
    assert [h["score"] for h in out] == [0.8, 0.45]


def test_select_hits_limit():
    hits = [_hit(0.9 - i / 100) for i in range(10)]
    assert len(select_hits(hits, k=3)) == 3


def test_select_hits_sorted_desc():
    hits = [_hit(0.4), _hit(0.7), _hit(0.5)]
    assert [h["score"] for h in select_hits(hits)] == [0.7, 0.5, 0.4]


def test_select_hits_empty():
    assert select_hits([_hit(0.1)]) == []
    assert select_hits([]) == []


def test_build_context_numbering():
    ctx = build_context([_hit(0.8, "a.pdf", "A"), _hit(0.7, "b.pdf", "B")])
    assert ctx.startswith("[1] a.pdf: A")
    assert "[2] b.pdf: B" in ctx


def test_citation_numbers_dedup():
    assert citation_numbers("A [1] B [2] C [1] D [9]") == [1, 2, 9]


def test_citation_numbers_empty():
    assert citation_numbers("χωρίς παραπομπές") == []


def test_build_prompt_contains_question_and_context():
    prompt = build_prompt("Ποιο είναι το ορόσημο;", [
        _hit(0.8, "plan.pdf", "Ορόσημο M1: 2026-03")])
    assert "Ποιο είναι το ορόσημο;" in prompt
    assert "plan.pdf" in prompt
    assert "[1]" in prompt
