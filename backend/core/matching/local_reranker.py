"""Local cross-encoder reranker — αντικαθιστά το Jina (άδειο/402) στο matching.

ΓΙΑΤΙ: το Jina επέστρεφε 402 (Payment Required) και το rerank έπεφτε ΣΙΩΠΗΛΑ
στην embedding similarity — χάναμε το quality boost εδώ και μέρες. Το τοπικό
BAAI/bge-reranker-v2-m3: **ελληνικά άριστα** (σχετικό 0.97 vs άσχετο 0.0 στο
live smoke), **18ms/pair**, δωρεάν, χωρίς rate limits.

Αρχιτεκτονική (δύο επίπεδα):
1. **Local AI service** (``tendersense-ai``, 127.0.0.1:8310) — προτιμώμενο:
   ένα process φορτώνει το μοντέλο ΜΙΑ φορά για όλους τους workers.
2. **In-process fallback**: αν το service δεν τρέχει, φορτώνει τοπικά
   (lazy ~2.3GB/worker). Warning log ΠΑΝΤΑ — ποτέ σιωπηλό degradation.

Interface: **ίδιο με jina.client.rerank** (drop-in) — επιστρέφει
``JinaRerankResult(index, relevance_score)`` ώστε το ``_apply_rerank_scores``
να δουλεύει αυτούσιο.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from loguru import logger

from backend.core.jina.client import JinaRerankResult

_model: Any = None
_model_lock = threading.Lock()
_client: Any = None
_client_lock = threading.Lock()
service_fail_streak = 0
_modal_fail_until = 0.0


def _get_model() -> Any:
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                from sentence_transformers import CrossEncoder

                from backend.config import get_settings

                s = get_settings()
                t0 = time.time()
                _model = CrossEncoder(s.rerank_model,
                                      max_length=s.rerank_max_length)
                logger.info("local reranker: {} loaded in {:.1f}s",
                            s.rerank_model, time.time() - t0)
    return _model


def local_rerank(
    *, query: str, documents: list[str], top_n: int,
) -> list[JinaRerankResult]:
    """In-process — ίδιο signature/επιστροφή με το jina.client.rerank."""
    model = _get_model()
    pairs = [(query, doc) for doc in documents]
    scores = model.predict(pairs, batch_size=16)
    results = [
        JinaRerankResult(index=i, relevance_score=float(score))
        for i, score in enumerate(scores)
    ]
    results.sort(key=lambda r: r.relevance_score, reverse=True)
    return results[:top_n] if top_n else results


def _get_http_client() -> Any:
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                import httpx

                from backend.config import get_settings

                s = get_settings()
                _client = httpx.Client(base_url=s.local_ai_url.rstrip("/"),
                                       timeout=s.local_ai_timeout_sec)
    return _client


def _service_rerank(
    *, query: str, documents: list[str], top_n: int,
) -> list[JinaRerankResult]:
    resp = _get_http_client().post(
        "/rerank",
        json={"query": query, "documents": documents, "top_n": top_n},
    )
    resp.raise_for_status()
    return [
        JinaRerankResult(index=int(item["index"]),
                         relevance_score=float(item["score"]))
        for item in resp.json()
    ]


def _modal_rerank(
    *, query: str, documents: list[str], top_n: int,
) -> list[JinaRerankResult]:
    import httpx

    from backend.config import get_settings

    s = get_settings()
    if time.monotonic() < _modal_fail_until:
        raise RuntimeError("Modal reranker is in CPU fallback cooldown")
    if not (s.modal_rerank_url and s.modal_rerank_key and s.modal_rerank_secret):
        raise RuntimeError("Modal reranker endpoint is not configured")
    pairs = [[query, doc] for doc in documents]
    with httpx.Client(timeout=s.modal_rerank_timeout_sec) as client:
        resp = client.post(
            s.modal_rerank_url,
            headers={
                "Modal-Key": s.modal_rerank_key,
                "Modal-Secret": s.modal_rerank_secret,
            },
            json={"pairs": pairs, "request_id": "matching"},
        )
    resp.raise_for_status()
    scores = resp.json().get("scores")
    if not isinstance(scores, list) or len(scores) != len(documents):
        raise RuntimeError("Modal reranker returned an invalid score vector")
    results = [
        JinaRerankResult(index=i, relevance_score=float(score))
        for i, score in enumerate(scores)
    ]
    results.sort(key=lambda r: r.relevance_score, reverse=True)
    return results[:top_n] if top_n else results


def rerank_auto(
    *, query: str, documents: list[str], top_n: int,
) -> list[JinaRerankResult]:
    """Modal GPU -> local service -> in-process -> Jina fallback."""
    global service_fail_streak, _modal_fail_until
    from backend.config import get_settings

    s = get_settings()
    use_modal = s.rerank_provider == "modal"
    if s.rerank_provider == "auto":
        from backend.core.matching.rerank_control import modal_active
        use_modal = modal_active()
    if use_modal:
        try:
            results = _modal_rerank(query=query, documents=documents, top_n=top_n)
            _modal_fail_until = 0.0
            return results
        except Exception as exc:  # noqa: BLE001
            _modal_fail_until = time.monotonic() + max(30, int(s.modal_rerank_cooldown_sec))
            logger.warning(
                "Modal rerank failed: {} - CPU fallback for {}s",
                exc, max(30, int(s.modal_rerank_cooldown_sec)))
    if s.rerank_provider in ("local", "modal", "auto"):
        try:
            results = _service_rerank(query=query, documents=documents,
                                      top_n=top_n)
            service_fail_streak = 0
            return results
        except Exception as exc:  # noqa: BLE001
            service_fail_streak += 1
            logger.warning(
                "local AI service rerank failed (streak={}): {} - "
                "in-process fallback", service_fail_streak, exc)
        try:
            return local_rerank(query=query, documents=documents, top_n=top_n)
        except Exception as exc:  # noqa: BLE001
            logger.warning("in-process local rerank failed: {}", exc)
            if not s.jina_reranker_enabled:
                raise
    from backend.core.jina.client import rerank as jina_rerank

    return jina_rerank(query=query, documents=documents, top_n=top_n)
