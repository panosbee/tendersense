from __future__ import annotations

from types import SimpleNamespace

from backend.core.jina.client import JinaRerankResult
from backend.core.matching import local_reranker


def test_modal_failure_falls_back_to_cpu(monkeypatch) -> None:
    settings = SimpleNamespace(
        rerank_provider="modal",
        modal_rerank_cooldown_sec=30,
        jina_reranker_enabled=False,
    )
    monkeypatch.setattr("backend.config.get_settings", lambda: settings)
    monkeypatch.setattr(
        local_reranker, "_modal_rerank",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("credits exhausted")))
    monkeypatch.setattr(
        local_reranker, "_service_rerank",
        lambda **kwargs: [JinaRerankResult(index=1, relevance_score=0.9)])
    local_reranker._modal_fail_until = 0.0
    result = local_reranker.rerank_auto(
        query="q", documents=["a", "b"], top_n=1)
    assert result[0].index == 1
    assert local_reranker._modal_fail_until > 0
