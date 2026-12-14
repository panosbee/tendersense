"""Jina API client helpers used by retrieval flows."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Sequence
from urllib.parse import urlencode

import httpx
from loguru import logger

from backend.config import get_settings


# ── Rerank rate-limit cooldown ─────────────────────────────────────────────
# Jina's free tier aggressively rate-limits the rerank endpoint. When we hit a
# 429 we back off for a cooldown window so subsequent calls short-circuit and
# return an empty result (callers fall back to Chroma similarity order) instead
# of spamming the upstream and the logs.
_RERANK_COOLDOWN_SECONDS = 60.0
_rerank_lock = threading.Lock()
_rerank_cooldown_until: float = 0.0


def _rerank_in_cooldown() -> float:
    """Return remaining cooldown seconds (0 if not in cooldown)."""
    now = time.monotonic()
    with _rerank_lock:
        remaining = _rerank_cooldown_until - now
    return max(0.0, remaining)


def _trip_rerank_cooldown(reason: str) -> None:
    global _rerank_cooldown_until
    with _rerank_lock:
        _rerank_cooldown_until = time.monotonic() + _RERANK_COOLDOWN_SECONDS
    logger.warning(
        "jina rerank: tripping {}s cooldown after {}", _RERANK_COOLDOWN_SECONDS, reason
    )


@dataclass(frozen=True)
class JinaRerankResult:
    index: int
    relevance_score: float


@dataclass(frozen=True)
class JinaClassifyPrediction:
    label: str
    score: float


@dataclass(frozen=True)
class JinaClassifyResult:
    index: int
    prediction: str
    score: float
    predictions: list[JinaClassifyPrediction]


@dataclass(frozen=True)
class JinaReaderResult:
    url: str
    title: str | None
    description: str | None
    content: str


@dataclass(frozen=True)
class JinaSearchResult:
    title: str
    url: str
    description: str | None
    content: str | None


@dataclass(frozen=True)
class JinaSegmentResult:
    num_tokens: int
    chunks: list[str]
    tokenizer: str | None = None
    raw: dict[str, Any] | None = None


@dataclass(frozen=True)
class JinaDeepSearchResult:
    content: str
    raw: dict[str, Any]


def _require_key() -> str:
    settings = get_settings()
    key = settings.jina_api_key or settings.embedding_api_key
    if not key:
        raise RuntimeError("JINA_API_KEY is required for Jina services")
    return key


def _headers(*, accept_json: bool = True) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {_require_key()}",
        "User-Agent": "TenderSense/0.2 (+https://tendersense.gr)",
    }
    if accept_json:
        headers["Accept"] = "application/json"
    return headers


def rerank(
    *,
    query: str,
    documents: Sequence[str],
    top_n: int | None = None,
) -> list[JinaRerankResult]:
    settings = get_settings()
    if not settings.jina_reranker_enabled:
        return []

    cleaned_documents = [(doc or "").strip() or " " for doc in documents]
    if not query.strip() or not cleaned_documents:
        return []

    cooldown_remaining = _rerank_in_cooldown()
    if cooldown_remaining > 0:
        logger.debug(
            "jina rerank: skipping call (cooldown {:.1f}s remaining)",
            cooldown_remaining,
        )
        return []

    payload = {
        "model": settings.jina_reranker_model,
        "query": query,
        "documents": cleaned_documents,
        "return_documents": False,
    }
    if top_n is not None:
        payload["top_n"] = max(1, min(int(top_n), len(cleaned_documents)))

    base_url = (settings.jina_api_url or settings.embedding_base_url).rstrip("/")
    with httpx.Client(timeout=settings.jina_reranker_timeout_sec) as client:
        response = client.post(
            f"{base_url}/rerank",
            headers=_headers(),
            json=payload,
        )
    if response.status_code == 429:
        _trip_rerank_cooldown("HTTP 429 Too Many Requests")
        return []
    response.raise_for_status()
    body = response.json()
    results = body.get("results") or []
    return [
        JinaRerankResult(
            index=int(item["index"]),
            relevance_score=float(item.get("relevance_score") or 0.0),
        )
        for item in results
        if "index" in item
    ]


def classify_zero_shot(
    *,
    inputs: Sequence[str],
    labels: Sequence[str],
    model: str | None = None,
    timeout: float | None = None,
) -> list[JinaClassifyResult]:
    """Zero-shot classify input texts against a fixed label set.

    Uses Jina's /classify endpoint backed by an embeddings model. Returns one
    `JinaClassifyResult` per input, with the top prediction plus the full
    per-label score distribution sorted by score desc.
    """
    settings = get_settings()
    if not settings.jina_classifier_enabled:
        raise RuntimeError("Jina Classifier is disabled")

    cleaned_inputs = [(text or "").strip() for text in inputs]
    cleaned_inputs = [t for t in cleaned_inputs if t]
    cleaned_labels = [(lbl or "").strip() for lbl in labels]
    cleaned_labels = [l for l in cleaned_labels if l]
    if not cleaned_inputs or len(cleaned_labels) < 2:
        raise ValueError("classify_zero_shot requires non-empty inputs and >=2 labels")

    payload = {
        "model": model or settings.jina_classifier_model,
        "input": cleaned_inputs,
        "labels": cleaned_labels,
    }
    base_url = (settings.jina_api_url or settings.embedding_base_url).rstrip("/")
    with httpx.Client(timeout=timeout or settings.jina_classifier_timeout_sec) as client:
        response = client.post(
            f"{base_url}/classify",
            headers=_headers(),
            json=payload,
        )
    response.raise_for_status()
    body = response.json()
    raw_items = body.get("data") or body.get("results") or []
    results: list[JinaClassifyResult] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        idx = int(item.get("index", len(results)))
        preds_raw = item.get("predictions") or []
        preds = [
            JinaClassifyPrediction(
                label=str(p.get("label") or ""),
                score=float(p.get("score") or 0.0),
            )
            for p in preds_raw
            if isinstance(p, dict) and p.get("label")
        ]
        preds.sort(key=lambda p: p.score, reverse=True)
        top_label = str(item.get("prediction") or (preds[0].label if preds else ""))
        top_score = float(item.get("score") or (preds[0].score if preds else 0.0))
        results.append(
            JinaClassifyResult(
                index=idx,
                prediction=top_label,
                score=top_score,
                predictions=preds,
            )
        )
    results.sort(key=lambda r: r.index)
    return results


def read_url(
    *,
    url: str,
    return_format: str = "markdown",
    timeout: float | None = None,
) -> JinaReaderResult:
    """Read a public URL through Jina Reader and return LLM-friendly text."""
    settings = get_settings()
    if not settings.jina_reader_enabled:
        raise RuntimeError("Jina Reader is disabled")
    target = (url or "").strip()
    if not target.lower().startswith(("http://", "https://")):
        raise ValueError("Jina Reader requires an http/https URL")

    endpoint = f"{settings.jina_reader_url.rstrip('/')}/{target}"
    headers = _headers()
    if return_format:
        headers["X-Return-Format"] = return_format
    with httpx.Client(timeout=timeout or settings.jina_reader_timeout_sec, follow_redirects=True) as client:
        response = client.get(endpoint, headers=headers)
    response.raise_for_status()
    body = response.json()
    data = body.get("data") if isinstance(body, dict) else None
    data = data if isinstance(data, dict) else body
    return JinaReaderResult(
        url=str(data.get("url") or target),
        title=data.get("title"),
        description=data.get("description"),
        content=str(data.get("content") or data.get("text") or ""),
    )


def search_web(*, query: str, top_n: int = 10, timeout: float | None = None) -> list[JinaSearchResult]:
    """Search the web through Jina Search and return normalized result items."""
    settings = get_settings()
    if not settings.jina_search_enabled:
        raise RuntimeError("Jina Search is disabled")
    search_query = (query or "").strip()
    if not search_query:
        return []

    endpoint = f"{settings.jina_search_url.rstrip('/')}/?{urlencode({'q': search_query})}"
    with httpx.Client(timeout=timeout or settings.jina_search_timeout_sec, follow_redirects=True) as client:
        response = client.get(endpoint, headers=_headers())
    response.raise_for_status()
    body = response.json()
    items = body.get("data") if isinstance(body, dict) else []
    results: list[JinaSearchResult] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        item_url = str(item.get("url") or "").strip()
        if not item_url:
            continue
        results.append(
            JinaSearchResult(
                title=str(item.get("title") or item_url),
                url=item_url,
                description=item.get("description"),
                content=item.get("content"),
            )
        )
        if len(results) >= max(1, top_n):
            break
    return results


def _split_for_segmenter(content: str, max_chars: int = 60_000) -> list[str]:
    text = content.strip()
    if len(text) <= max_chars:
        return [text] if text else []
    pieces: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(current) + len(paragraph) + 2 <= max_chars:
            current = f"{current}\n\n{paragraph}" if current else paragraph
            continue
        if current:
            pieces.append(current)
        if len(paragraph) <= max_chars:
            current = paragraph
        else:
            for start in range(0, len(paragraph), max_chars):
                pieces.append(paragraph[start : start + max_chars])
            current = ""
    if current:
        pieces.append(current)
    return pieces


def segment_text(
    *,
    content: str,
    tokenizer: str = "cl100k_base",
    return_chunks: bool = True,
    return_tokens: bool = False,
    max_chunk_length: int | None = None,
    timeout: float | None = None,
) -> JinaSegmentResult:
    """Tokenize/segment text with Jina Segmenter."""
    settings = get_settings()
    if not settings.jina_segmenter_enabled:
        raise RuntimeError("Jina Segmenter is disabled")
    text = (content or "").strip()
    if not text:
        return JinaSegmentResult(num_tokens=0, chunks=[], tokenizer=tokenizer, raw={})

    endpoint = f"{(settings.jina_api_url or settings.embedding_base_url).rstrip('/')}/segment"
    headers = _headers()
    headers["Content-Type"] = "application/json"
    aggregate_tokens = 0
    aggregate_chunks: list[str] = []
    raw_parts: list[dict[str, Any]] = []
    with httpx.Client(timeout=timeout or settings.jina_segmenter_timeout_sec) as client:
        for piece in _split_for_segmenter(text):
            payload: dict[str, Any] = {
                "content": piece,
                "tokenizer": tokenizer,
                "return_chunks": return_chunks,
                "return_tokens": return_tokens,
            }
            if max_chunk_length is not None:
                payload["max_chunk_length"] = max(1, int(max_chunk_length))
            response = client.post(endpoint, headers=headers, json=payload)
            response.raise_for_status()
            body = response.json()
            raw_parts.append(body)
            aggregate_tokens += int(body.get("num_tokens") or 0)
            for chunk in body.get("chunks") or []:
                chunk_text = str(chunk or "").strip()
                if chunk_text:
                    aggregate_chunks.append(chunk_text)
    return JinaSegmentResult(
        num_tokens=aggregate_tokens,
        chunks=aggregate_chunks,
        tokenizer=tokenizer,
        raw={"parts": raw_parts},
    )


def deep_search(
    *,
    query: str,
    system_prompt: str | None = None,
    reasoning_effort: str = "medium",
    budget_tokens: int | None = None,
    timeout: float | None = None,
) -> JinaDeepSearchResult:
    """Run Jina DeepSearch through its OpenAI-compatible chat endpoint."""
    settings = get_settings()
    if not settings.jina_deepsearch_enabled:
        raise RuntimeError("Jina DeepSearch is disabled")
    deepsearch_query = (query or "").strip()
    if not deepsearch_query:
        raise ValueError("DeepSearch query cannot be empty")

    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": deepsearch_query})

    payload: dict[str, Any] = {
        "model": settings.jina_deepsearch_model,
        "messages": messages,
        "stream": False,
        "reasoning_effort": reasoning_effort,
    }
    if budget_tokens is not None:
        payload["budget_tokens"] = max(1, int(budget_tokens))

    endpoint = f"{settings.jina_deepsearch_url.rstrip('/')}/chat/completions"
    headers = _headers()
    headers["Content-Type"] = "application/json"
    effective_timeout = timeout or settings.jina_deepsearch_timeout_sec
    started = time.perf_counter()
    logger.info(
        "jina deepsearch: request model={} effort={} budget={} query_chars={} timeout={}s",
        settings.jina_deepsearch_model,
        reasoning_effort,
        payload.get("budget_tokens"),
        len(deepsearch_query),
        effective_timeout,
    )
    with httpx.Client(timeout=effective_timeout) as client:
        response = client.post(endpoint, headers=headers, json=payload)
    if response.status_code >= 400:
        logger.warning(
            "jina deepsearch: HTTP {} after {:.1f}s body={!r}",
            response.status_code,
            time.perf_counter() - started,
            response.text[:1200],
        )
    response.raise_for_status()
    body = response.json()
    choices = body.get("choices") or []
    content = ""
    if choices:
        message = choices[0].get("message") or {}
        content = str(message.get("content") or "")
    logger.info(
        "jina deepsearch: response in {:.1f}s content_chars={} raw_keys={}",
        time.perf_counter() - started,
        len(content),
        list(body.keys()),
    )
    return JinaDeepSearchResult(content=content, raw=body)