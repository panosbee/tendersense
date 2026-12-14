"""Tests: InvestSense Deal Brief — evidence format, abstention, LLM mock."""
from __future__ import annotations

import asyncio

from backend.core.investsense import briefs


def _mandate() -> dict:
    return {"title": "Data centers", "sectors": ["data center"],
            "ticket_min_eur": 50_000_000, "ticket_max_eur": 200_000_000,
            "geographies": ["Ελλάδα"], "notes": ""}


def _matches() -> list[dict]:
    return [{"score": 0.87, "reasons": ["Τομέας: data center"],
             "title": "Νέο DC στην Κρήτη", "stage": "planning",
             "signal_type": "investment_plan", "budget_eur": 120_000_000,
             "authority": "ΥΠΑΝ", "source": "greece_20",
             "source_url": "https://example.gr/x", "mis": "123",
             "contractors": ["ΟΤΕ"]}]


def test_format_matches_contains_evidence() -> None:
    text = briefs._format_matches(_matches())
    assert "Νέο DC στην Κρήτη" in text
    assert "€120,000,000" in text
    assert "https://example.gr/x" in text
    assert "ΟΤΕ" in text
    assert "0.87" in text
    assert "planning" in text


def test_mandate_block_fields() -> None:
    text = briefs._mandate_block(_mandate())
    assert "Data centers" in text
    assert "data center" in text
    assert "Ticket:" in text
    assert "Ελλάδα" in text


def test_brief_abstains_without_matches() -> None:
    out = asyncio.run(briefs.generate_brief(_mandate(), []))
    assert "INSUFFICIENT DATA" in out["brief_md"]
    assert out["model"] is None
    assert out["sources_count"] == 0
    assert "αποτελεί" in out["disclaimer"]


def test_brief_calls_llm_with_evidence(monkeypatch) -> None:
    captured: dict = {}

    class _Completions:
        async def create(self, **kwargs):
            captured.update(kwargs)

            class _Msg:
                content = "## Ουσία\n- Δοκιμή [1]"

            class _Choice:
                message = _Msg()

            class _Resp:
                choices = [_Choice()]

            return _Resp()

    class _Chat:
        completions = _Completions()

    class _Client:
        chat = _Chat()

    monkeypatch.setattr(briefs, "get_llm_client", lambda: _Client())
    out = asyncio.run(briefs.generate_brief(_mandate(), _matches()))
    assert "Ουσία" in out["brief_md"]
    assert out["sources_count"] == 1
    assert out["model"]
    user_msg = captured["messages"][1]["content"]
    assert "Νέο DC στην Κρήτη" in user_msg
    assert "€120,000,000" in user_msg
    assert "https://example.gr/x" in user_msg
    assert captured.get("extra_body")
    assert captured["temperature"] == 0.2
