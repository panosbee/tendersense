"""Tests: Mandate PDF extraction — coerce/abstention/LLM mock."""
from __future__ import annotations

import asyncio

from backend.core.investsense import extraction as ex


def test_coerce_non_mandate() -> None:
    out = ex._coerce({"is_mandate": False, "reason": "τιμοκατάλογος"})
    assert out["is_mandate"] is False
    assert out["fields"] is None
    assert "τιμοκατάλογος" in out["reason"]


def test_coerce_mandate_cleans_and_swaps() -> None:
    out = ex._coerce({
        "is_mandate": True,
        "title": "  Data center platform  ",
        "sectors": ["data center", "data center", "ΑΠΕ", "", "  "],
        "ticket_min_eur": 150_000_000,
        "ticket_max_eur": 50_000_000,
        "geographies": ["Ελλάδα", "Ιταλία"],
        "summary": "Στρατηγική επένδυση.",
        "confidence": 1.7,
        "evidence": {"ticket": "€50-150M"},
    })
    assert out["is_mandate"] is True
    f = out["fields"]
    assert f["title"] == "Data center platform"
    assert f["sectors"] == ["data center", "ΑΠΕ"]
    assert f["ticket_min_eur"] == 50_000_000
    assert f["ticket_max_eur"] == 150_000_000
    assert f["confidence"] == 1.0
    assert f["evidence"]["ticket"] == "€50-150M"


def test_coerce_never_invents_numbers() -> None:
    out = ex._coerce({"is_mandate": True, "title": "X",
                      "ticket_min_eur": -5, "ticket_max_eur": "abc",
                      "confidence": "bad"})
    f = out["fields"]
    assert f["ticket_min_eur"] is None
    assert f["ticket_max_eur"] is None
    assert f["confidence"] == 0.6


def test_coerce_empty_mandate_falls_back_to_abstain() -> None:
    out = ex._coerce({"is_mandate": True, "title": "", "sectors": []})
    assert out["is_mandate"] is False
    assert out["fields"] is None


class _FakeResult:
    def __init__(self, text: str):
        self.text = text
        self.pages: list = []
        self.page_count = 1
        self.used_ocr = False
        self.warnings: list = []


class _Completions:
    def __init__(self, content: str):
        self.content = content
        self.captured: dict = {}

    async def create(self, **kwargs):
        self.captured.update(kwargs)

        class _Msg:
            content = self.content

        class _Choice:
            message = _Msg()

        class _Resp:
            choices = [_Choice()]

        return _Resp()


class _Client:
    def __init__(self, content: str):
        self.completions = _Completions(content)

        class _Chat:
            pass

        self.chat = type("_Chat", (), {"completions": self.completions})()


def test_extract_short_text_abstains(monkeypatch) -> None:
    monkeypatch.setattr(ex, "extract_pdf_text",
                        lambda data, max_pages=None: _FakeResult("   "))
    out = asyncio.run(ex.extract_mandate_from_pdf(b"%PDF-fake"))
    assert out["is_mandate"] is False
    assert out["fields"] is None


def test_extract_calls_llm_with_document_text(monkeypatch) -> None:
    doc = "Investment mandate: στόχευση σε data centers. Ticket €50-150M. " * 3
    monkeypatch.setattr(ex, "extract_pdf_text",
                        lambda data, max_pages=None: _FakeResult(doc))
    client = _Client(
        '{"is_mandate": true, "title": "DC mandate", '
        '"sectors": ["data center"], "ticket_min_eur": 50000000, '
        '"ticket_max_eur": 150000000, "geographies": ["Ελλάδα"], '
        '"summary": "s", "confidence": 0.9, "evidence": {}}')
    monkeypatch.setattr(ex, "get_llm_client", lambda: client)
    out = asyncio.run(ex.extract_mandate_from_pdf(b"%PDF-fake"))
    assert out["is_mandate"] is True
    assert out["fields"]["ticket_min_eur"] == 50_000_000
    user_msg = client.completions.captured["messages"][1]["content"]
    assert "data centers" in user_msg
    assert client.completions.captured.get("response_format") == {
        "type": "json_object"}
