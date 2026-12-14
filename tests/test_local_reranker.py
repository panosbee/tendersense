"""Tests για τον local reranker — service-first + in-process fallback."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.jina.client import JinaRerankResult
from backend.core.matching import local_reranker


class _FakeModel:
    def predict(self, pairs, batch_size=16):  # noqa: ANN001
        return [0.9, 0.1, 0.5][: len(pairs)]


def _settings(**kw):
    base = dict(
        rerank_provider="local",
        jina_reranker_enabled=False,
        local_ai_url="http://127.0.0.1:8310",
        local_ai_timeout_sec=5.0,
        rerank_model="test-model",
        rerank_max_length=512,
    )
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture(autouse=True)
def _reset_streak():
    local_reranker.service_fail_streak = 0
    yield
    local_reranker.service_fail_streak = 0


def test_local_rerank_sorts_and_limits(monkeypatch) -> None:
    monkeypatch.setattr(local_reranker, "_model", _FakeModel())
    results = local_reranker.local_rerank(
        query="συντήρηση λογισμικού",
        documents=["doc-a", "doc-b", "doc-c"],
        top_n=2,
    )
    assert len(results) == 2
    assert results[0].index == 0 and results[0].relevance_score == 0.9
    assert results[1].index == 2 and results[1].relevance_score == 0.5


def test_rerank_auto_prefers_service(monkeypatch) -> None:
    monkeypatch.setattr("backend.config.get_settings", lambda: _settings())
    called: dict = {}

    def fake_service(*, query, documents, top_n):  # noqa: ANN001
        called["service"] = True
        return [JinaRerankResult(index=1, relevance_score=0.99)]

    monkeypatch.setattr(local_reranker, "_service_rerank", fake_service)
    results = local_reranker.rerank_auto(query="q", documents=["a", "b"],
                                         top_n=1)
    assert called.get("service") is True
    assert results[0].relevance_score == 0.99
    assert local_reranker.service_fail_streak == 0


def test_rerank_auto_service_failure_falls_back_in_process(monkeypatch) -> None:
    monkeypatch.setattr("backend.config.get_settings", lambda: _settings())

    def _boom(*, query, documents, top_n):  # noqa: ANN001
        raise RuntimeError("service down")

    monkeypatch.setattr(local_reranker, "_service_rerank", _boom)
    monkeypatch.setattr(local_reranker, "_model", _FakeModel())
    results = local_reranker.rerank_auto(query="q", documents=["a", "b", "c"],
                                         top_n=2)
    assert results[0].relevance_score == 0.9
    assert local_reranker.service_fail_streak == 1


def test_rerank_auto_all_local_fail_falls_back_to_jina(monkeypatch) -> None:
    monkeypatch.setattr("backend.config.get_settings",
                        lambda: _settings(jina_reranker_enabled=True))

    def _boom(*, query=None, documents=None, top_n=None):  # noqa: ANN001
        raise RuntimeError("down")

    monkeypatch.setattr(local_reranker, "_service_rerank", _boom)
    monkeypatch.setattr(local_reranker, "_get_model", _boom)
    calls: dict = {}

    def fake_jina_rerank(*, query, documents, top_n):  # noqa: ANN001
        calls["used"] = True
        return []

    import backend.core.jina.client as jina_client
    monkeypatch.setattr(jina_client, "rerank", fake_jina_rerank)
    local_reranker.rerank_auto(query="q", documents=["a"], top_n=1)
    assert calls.get("used") is True


def test_rerank_auto_raises_when_everything_down(monkeypatch) -> None:
    monkeypatch.setattr("backend.config.get_settings", lambda: _settings())

    def _boom(*, query=None, documents=None, top_n=None):  # noqa: ANN001
        raise RuntimeError("down")

    monkeypatch.setattr(local_reranker, "_service_rerank", _boom)
    monkeypatch.setattr(local_reranker, "_get_model", _boom)
    with pytest.raises(RuntimeError):
        local_reranker.rerank_auto(query="q", documents=["a"], top_n=1)
