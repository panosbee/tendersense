"""Tests για το AI relevance gate των Future Tender Twins (χωρίς DB)."""
from __future__ import annotations

import asyncio

import pytest

from backend.core.agent.future_twin import relevance as rel


def _twin(key: str = "9ΠΡ2465ΧΘΞ-Ι76", **fields) -> dict:
    base_fields = {
        "cpv_families": {"abstained": False, "value": ["64", "32"]},
        "budget": {"abstained": False, "value": {"min": 100000, "max": 150000}},
        "publication_window": {"value": {"from": "2026-10-01", "to": "2026-10-20"}},
    }
    base_fields.update(fields)
    return {"key": key, "project_title": "Δορυφορικές επικοινωνίες Δήμου",
            "updated_at": "2026-09-22T10:00:00", "fields": base_fields}


def test_twin_line_mechanics() -> None:
    line = rel._twin_line(_twin())
    assert "key=9ΠΡ2465ΧΘΞ-Ι76" in line
    assert "64,32" in line
    assert "€100,000" in line
    assert "2026-10-01" in line


def test_twin_line_abstentions() -> None:
    line = rel._twin_line(_twin(
        cpv_families={"abstained": True},
        budget={"abstained": True},
        publication_window={"abstained": True},
    ))
    assert "άγνωστο" in line
    assert "άγνωστος" in line


def test_fingerprint_depends_on_twin_and_catalog() -> None:
    t = _twin()
    fp1 = rel._fingerprint(t, "cat-a")
    assert fp1 == rel._fingerprint(t, "cat-a")
    assert fp1 != rel._fingerprint(t, "cat-b")
    # Το updated_at ΔΕΝ ακυρώνει την κρίση (τα twins ανανεώνονται κάθε 30').
    t2 = _twin()
    t2["updated_at"] = "2026-09-23T10:00:00"
    assert fp1 == rel._fingerprint(t2, "cat-a")
    # Αλλαγή ΟΥΣΙΑΣ (CPV) → νέο fingerprint → νέα κρίση.
    t3 = _twin()
    t3["fields"]["cpv_families"] = {"abstained": False, "value": ["33"]}
    assert fp1 != rel._fingerprint(t3, "cat-a")


def test_fingerprint_ignores_budget_window_churn() -> None:
    """Incident Nova: budget/window επανυπολογίζονται κάθε refresh και
    ακύρωναν 22/25 «σχετικά» verdicts → το section εξαφανιζόταν!"""
    t = _twin()
    fp1 = rel._fingerprint(t, "cat-a")
    t2 = _twin()
    t2["fields"]["budget"] = {"abstained": False,
                              "value": {"min": 90000, "max": 111000}}
    t2["fields"]["publication_window"] = {
        "value": {"from": "2026-11-01", "to": "2026-11-30"}}
    assert fp1 == rel._fingerprint(t2, "cat-a")  # τα νούμερα ΔΕΝ ακυρώνουν
    # Αλλαγή τίτλου (ουσία) → νέο fingerprint → νέα κρίση.
    t3 = _twin()
    t3["project_title"] = "Άλλο έργο"
    assert fp1 != rel._fingerprint(t3, "cat-a")


def test_relevance_first_pool_cached_relevant_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Universal incident-fix: τα cached «σχετικά» ΔΕΝ χάνονται στη δεξαμενή."""
    async def fake_get(uid, corpus, keys, **kw):  # noqa: ANN001, ANN003
        return {"B": {"relevant": True}, "C": {"relevant": False}}

    monkeypatch.setattr(rel.verdict_store, "get_verdicts", fake_get)
    items = [_twin("A"), _twin("B"), _twin("C"), _twin("D")]
    pool = asyncio.run(rel.relevance_first_pool("u1", items, size=10))
    assert [t["key"] for t in pool] == ["B", "A", "C", "D"]


def test_relevance_first_pool_size_and_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_get(uid, corpus, keys, **kw):  # noqa: ANN001, ANN003
        return {"B": {"relevant": True}}

    monkeypatch.setattr(rel.verdict_store, "get_verdicts", fake_get)
    items = [_twin("A"), _twin("B"), _twin("C")]
    pool = asyncio.run(rel.relevance_first_pool("u1", items, size=2))
    assert [t["key"] for t in pool] == ["B", "A"]
    assert asyncio.run(rel.relevance_first_pool("u1", [], size=5)) == []


class _Msg:
    def __init__(self, content: str):
        self.content = content


class _Choice:
    def __init__(self, content: str):
        self.message = _Msg(content)


class _Usage:
    prompt_tokens = 120
    completion_tokens = 60


class _Resp:
    def __init__(self, content: str):
        self.choices = [_Choice(content)]
        self.usage = _Usage()


class _Completions:
    def __init__(self, content: str):
        self._content = content

    async def create(self, **kwargs):  # noqa: ANN003
        return _Resp(self._content)


class _Chat:
    def __init__(self, content: str):
        self.completions = _Completions(content)

    async def create(self, **kwargs):  # pragma: no cover
        raise AssertionError("unused")


class _Client:
    def __init__(self, content: str):
        self.chat = _Chat(content)


def test_ai_batch_parses_fenced_json(monkeypatch: pytest.MonkeyPatch) -> None:
    content = (
        "```json\n"
        '{"items": ['
        '{"key": "K1", "relevant": true, "confidence": 0.9, "reason": "δορυφορικά δίκτυα"},'
        '{"key": "K2", "relevant": false, "confidence": 0.8, "reason": "έπιπλα"},'
        '{"key": "K3", "relevant": null, "confidence": 0.0, "reason": "ασαφές"}'
        "]}\n```"
    )
    monkeypatch.setattr(rel, "get_llm_client", lambda: _Client(content))
    twins = [_twin("K1"), _twin("K2"), _twin("K3")]
    out, cost = asyncio.run(rel._ai_batch("Space Hellas", "- υπηρεσίες", twins, "test-model"))
    assert out["K1"]["relevant"] is True
    assert out["K2"]["relevant"] is False
    assert out["K3"]["relevant"] is None
    assert out["K1"]["reason"] == "δορυφορικά δίκτυα"
    assert cost >= 0.0


def test_ai_batch_skips_invalid_items(monkeypatch: pytest.MonkeyPatch) -> None:
    content = '{"items": [{"relevant": true}, {"key": "K9", "relevant": "yes"}]}'
    monkeypatch.setattr(rel, "get_llm_client", lambda: _Client(content))
    out, _ = asyncio.run(rel._ai_batch("X", "- y", [_twin("K9")], "test-model"))
    assert set(out) == {"K9"}
    # μη-bool relevant → None (αποχή), όχι truthy coercion
    assert out["K9"]["relevant"] is None
