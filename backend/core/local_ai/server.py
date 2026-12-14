"""Local AI inference service — ένα process, πολλά τοπικά μοντέλα.

ΓΙΑΤΙ: αντί κάθε gunicorn worker να φορτώνει το reranker (~2.3GB × workers),
ένα μοναδικό process σερβίρει **rerank / embed / ner / morph** σε όλα τα app
processes μέσω HTTP (127.0.0.1:8310).

Κανόνες:
- Bind **127.0.0.1 μόνο** — ποτέ εξωτερικά.
- **Lazy per-model load** + thread-safe· φορτώνει μόνο ό,τι ζητηθεί.
- `/health` λέει την αλήθεια για το τι είναι loaded (μάθημα νεκρού Jina —
  όχι σιωπηλά degraded fallbacks).
- **ΚΑΝΕΝΑ LLM reasoning** — μόνο reranker/embeddings/NER/morphology (CPU).
- Αυτόνομο (env vars, χωρίς backend config/Mongo) ώστε να μην εξαρτάται από
  το app ούτε να το επηρεάζει.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="TenderSense Local AI", version="1.0.0")

_MODELS: dict[str, Any] = {}
_LOADING: dict[str, float] = {}
_LOAD_SECS: dict[str, float] = {}
_LOCKS: dict[str, threading.Lock] = {}
_REGISTRY_LOCK = threading.Lock()


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _get_model(name: str, loader: Callable[[], Any]) -> Any:
    model = _MODELS.get(name)
    if model is not None:
        return model
    with _REGISTRY_LOCK:
        lock = _LOCKS.setdefault(name, threading.Lock())
    with lock:
        model = _MODELS.get(name)
        if model is None:
            t0 = time.time()
            _LOADING[name] = t0
            try:
                model = loader()
            finally:
                _LOADING.pop(name, None)
            _MODELS[name] = model
            _LOAD_SECS[name] = round(time.time() - t0, 1)
    return model


def _load_reranker() -> Any:
    from sentence_transformers import CrossEncoder

    return CrossEncoder(
        _env("LOCAL_AI_RERANK_MODEL", "BAAI/bge-reranker-v2-m3"),
        max_length=int(_env("LOCAL_AI_RERANK_MAX_LENGTH", "1024")),
    )


def _load_embedder() -> Any:
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(_env("LOCAL_AI_EMBED_MODEL", "BAAI/bge-m3"))


def _load_gliner() -> Any:
    from gliner import GLiNER

    return GLiNER.from_pretrained(
        _env("LOCAL_AI_NER_MODEL", "urchade/gliner_multi-v2.1"))


class EmbedRequest(BaseModel):
    texts: list[str]
    batch_size: int = 16


class EmbedResponse(BaseModel):
    model: str
    dim: int
    vectors: list[list[float]]


class NerRequest(BaseModel):
    text: str
    labels: list[str]
    threshold: float = 0.5


class NerEntity(BaseModel):
    text: str
    label: str
    start: int
    end: int
    score: float


class NerResponse(BaseModel):
    entities: list[NerEntity]


class RerankRequest(BaseModel):
    query: str
    documents: list[str]
    top_n: int = 0


class RerankItem(BaseModel):
    index: int
    score: float


class HealthResponse(BaseModel):
    status: str
    models_loaded: dict[str, float]
    loading: list[str]
    pid: int


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        models_loaded=dict(_LOAD_SECS),
        loading=sorted(_LOADING),
        pid=os.getpid(),
    )


@app.post("/rerank", response_model=list[RerankItem])
def rerank(req: RerankRequest) -> list[RerankItem]:
    if not (req.query or "").strip() or not req.documents:
        raise HTTPException(status_code=422, detail="query/documents required")
    model = _get_model("rerank", _load_reranker)
    pairs = [(req.query, doc) for doc in req.documents]
    scores = model.predict(pairs, batch_size=16)
    results = sorted(
        (RerankItem(index=i, score=float(s)) for i, s in enumerate(scores)),
        key=lambda r: r.score,
        reverse=True,
    )
    return results[: req.top_n] if req.top_n else results


@app.post("/embed", response_model=EmbedResponse)
def embed(req: EmbedRequest) -> EmbedResponse:
    if not req.texts or any(not (t or "").strip() for t in req.texts):
        raise HTTPException(status_code=422, detail="non-empty texts required")
    model_name = _env("LOCAL_AI_EMBED_MODEL", "BAAI/bge-m3")
    model = _get_model("embed", _load_embedder)
    vectors = model.encode(
        req.texts, batch_size=req.batch_size, normalize_embeddings=True)
    rows = [v.tolist() for v in vectors]
    return EmbedResponse(
        model=model_name, dim=len(rows[0]) if rows else 0, vectors=rows)


@app.post("/ner", response_model=NerResponse)
def ner(req: NerRequest) -> NerResponse:
    if not (req.text or "").strip() or not req.labels:
        raise HTTPException(status_code=422, detail="text/labels required")
    model = _get_model("ner", _load_gliner)
    raw = model.predict_entities(req.text, req.labels,
                                 threshold=req.threshold)
    entities = [
        NerEntity(
            text=str(item.get("text", "")),
            label=str(item.get("label", "")),
            start=int(item.get("start", 0)),
            end=int(item.get("end", 0)),
            score=float(item.get("score", 0.0)),
        )
        for item in raw or []
    ]
    return NerResponse(entities=entities)
