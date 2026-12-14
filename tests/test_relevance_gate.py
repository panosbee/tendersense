"""Tests για το Unified Relevance Gate (χωρίς DB)."""
from __future__ import annotations

import asyncio

import pytest

from backend.core.ai import relevance_gate as rg


def test_item_key_prefers_stable_ids() -> None:
    assert rg.item_key({"ada": "ΡΒΧΡΟΡ1Π-Ξ1Ζ"}) == "ada:ΡΒΧΡΟΡ1Π-Ξ1Ζ"
    assert rg.item_key({"guid": "abc123"}) == "guid:abc123"
    assert rg.item_key({"title": "Α"}) == rg.item_key({"title": "Α"})
    assert rg.item_key({"title": "Α"}) != rg.item_key({"title": "Β"})


def test_det_cpv_verdict() -> None:
    roots = {"32", "64", "72"}
    assert rg._det_cpv_verdict({"cpv_codes": ["64214100"]}, "cpv_codes", roots) is True
    assert rg._det_cpv_verdict({"cpv_codes": ["33141420"]}, "cpv_codes", roots) is False
    assert rg._det_cpv_verdict({"cpv_codes": []}, "cpv_codes", roots) is None
    assert rg._det_cpv_verdict({"cpv_codes": ["64214100"]}, "cpv_codes", set()) is None


def test_item_line_has_text_and_cpvs() -> None:
    line = rg._item_line(
        {"ada": "ΑΔΑ1", "subject": "  Προμήθεια   δικτυακού εξοπλισμού  "},
        ("subject",),
        ["32420000 — Εξοπλισμός δικτύων"],
    )
    assert "key=ada:ΑΔΑ1" in line
    assert "Προμήθεια δικτυακού εξοπλισμού" in line
    assert "32420000" in line


def test_fingerprint_changes_with_context() -> None:
    item = {"ada": "ΑΔΑ1", "subject": "Δίκτυα", "cpv_codes": ["32420000"]}
    fp = rg._fingerprint(item, ("subject",), "cpv_codes", "ctx-a")
    assert fp == rg._fingerprint(item, ("subject",), "cpv_codes", "ctx-a")
    assert fp != rg._fingerprint(item, ("subject",), "cpv_codes", "ctx-b")
    item2 = dict(item, subject="Δίκτυα και τηλεπικοινωνίες")
    assert fp != rg._fingerprint(item2, ("subject",), "cpv_codes", "ctx-a")


class _Msg:
    def __init__(self, content: str):
        self.content = content


class _Choice:
    def __init__(self, content: str):
        self.message = _Msg(content)


class _Usage:
    prompt_tokens = 100
    completion_tokens = 50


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


class _Client:
    def __init__(self, content: str):
        self.chat = _Chat(content)


def test_ai_batch_parses_and_clamps(monkeypatch: pytest.MonkeyPatch) -> None:
    content = (
        "```json\n"
        '{"items": ['
        '{"key": "K1", "relevant": true, "score": 1.7, "reason": "δίκτυα"},'
        '{"key": "K2", "relevant": false, "score": 0.1, "reason": "άσχετο"},'
        '{"key": "K3", "relevant": null, "score": 0.5, "reason": "ασαφές"},'
        '{"key": "K4", "relevant": "yes", "score": "bad"}'
        "]}\n```"
    )
    monkeypatch.setattr(rg, "get_llm_client", lambda: _Client(content))
    out, cost = asyncio.run(rg._ai_batch("Space Hellas", "- κατάλογος", "- CPV",
                                          ["- key=K1 | x"], "test-model"))
    assert out["K1"]["relevant"] is True
    assert out["K1"]["score"] == 1.0  # clamp
    assert out["K2"]["relevant"] is False
    assert out["K3"]["relevant"] is None
    assert out["K4"]["relevant"] is None
    assert out["K4"]["score"] == 0.0
    assert cost >= 0.0
