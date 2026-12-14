"""Test: το LLM_PAUSED κόβει κάθε κλήση πριν φύγει από τη μηχανή."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import backend.core.ai.llm_client as lc


class FakeCompletions:
    called = 0

    @staticmethod
    async def create(**kw):
        FakeCompletions.called += 1
        return SimpleNamespace(choices=[])


def _fake_client():
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=FakeCompletions.create)))


@pytest.mark.asyncio
async def test_paused_blocks_all_calls(monkeypatch):
    client = _fake_client()
    lc._install_concurrency_guard(client)
    monkeypatch.setattr(lc, "get_settings", lambda: SimpleNamespace(llm_paused=True))
    with pytest.raises(lc.AIPausedError):
        await client.chat.completions.create(
            model="deepseek-flash", messages=[{"role": "user", "content": "x"}])
    assert FakeCompletions.called == 0


@pytest.mark.asyncio
async def test_unpaused_passes_through(monkeypatch):
    client = _fake_client()
    lc._install_concurrency_guard(client)
    monkeypatch.setattr(lc, "get_settings", lambda: SimpleNamespace(llm_paused=False))
    await client.chat.completions.create(
        model="deepseek-flash", messages=[{"role": "user", "content": "x"}])
    assert FakeCompletions.called == 1
