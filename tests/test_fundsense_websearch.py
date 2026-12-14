"""Tests για FundSense web search (open-source providers, pure)."""
from __future__ import annotations

import asyncio

import backend.core.fundsense.websearch as ws
from backend.core.fundsense.websearch import (
    normalize_ddgs,
    normalize_searx,
    search_web,
)


def test_normalize_ddgs() -> None:
    rows = normalize_ddgs([
        {"title": "T1", "href": "https://u/1", "body": "B1"},
        {"title": "", "href": "https://u/2", "body": "x"},
        {"title": "T3", "href": "", "body": "x"},
    ])
    assert rows == [{"title": "T1", "url": "https://u/1", "snippet": "B1"}]


def test_normalize_searx() -> None:
    rows = normalize_searx({"results": [
        {"title": "S1", "url": "https://s/1", "content": "C1"},
        {"title": "S2", "url": "", "content": "C2"},
    ]})
    assert rows == [{"title": "S1", "url": "https://s/1", "snippet": "C1"}]


def test_search_web_prefers_ddgs(monkeypatch) -> None:
    async def fake_ddgs(query, top_n):
        return [{"title": "D", "url": "u", "snippet": "s"}]

    async def fake_other(query, top_n):
        raise AssertionError("δεν έπρεπε να κληθεί")

    monkeypatch.setattr(ws, "_ddgs", fake_ddgs)
    monkeypatch.setattr(ws, "_searxng", fake_other)
    rows, note = asyncio.run(search_web("q"))
    assert rows and rows[0]["title"] == "D"
    assert note is None


def test_search_web_falls_back_to_searxng(monkeypatch) -> None:
    async def fail(query, top_n):
        raise RuntimeError("boom")

    async def ok(query, top_n):
        return [{"title": "S", "url": "u", "snippet": "s"}]

    monkeypatch.setattr(ws, "_ddgs", fail)
    monkeypatch.setattr(ws, "_searxng", ok)
    monkeypatch.setattr(ws, "_jina", fail)
    rows, note = asyncio.run(search_web("q"))
    assert rows and rows[0]["title"] == "S"
    assert "searxng" in (note or "")


def test_search_web_all_fail_reports_reasons(monkeypatch) -> None:
    async def fail(query, top_n):
        raise RuntimeError("boom")

    monkeypatch.setattr(ws, "_ddgs", fail)
    monkeypatch.setattr(ws, "_searxng", fail)
    monkeypatch.setattr(ws, "_jina", fail)
    rows, note = asyncio.run(search_web("q"))
    assert rows == []
    assert note is not None and note.startswith("web_unavailable:")
    assert "ddgs" in note


def test_search_web_empty_query() -> None:
    rows, note = asyncio.run(search_web("  "))
    assert rows == []
    assert note == "empty_query"
