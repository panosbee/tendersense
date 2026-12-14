"""Tests για το Local AI inference service (lazy load, rerank, validation)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.core.local_ai import server


class _FakeModel:
    def predict(self, pairs, batch_size: int = 16):
        return [float(len(doc) % 7) for _q, doc in pairs]


@pytest.fixture(autouse=True)
def _clean_state():
    server._MODELS.clear()
    server._LOAD_SECS.clear()
    server._LOADING.clear()
    yield
    server._MODELS.clear()
    server._LOAD_SECS.clear()
    server._LOADING.clear()


def test_health_ok():
    client = TestClient(server.app)
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["models_loaded"] == {}
    assert body["loading"] == []


def test_rerank_sorted_and_top_n(monkeypatch):
    monkeypatch.setattr(server, "_load_reranker", lambda: _FakeModel())
    client = TestClient(server.app)
    r = client.post(
        "/rerank",
        json={"query": "q", "documents": ["aa", "bbbbbbbb", "cccc"], "top_n": 2},
    )
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 2
    assert data[0]["score"] >= data[1]["score"]
    assert {"index", "score"} == set(data[0].keys())


def test_rerank_validation():
    client = TestClient(server.app)
    assert client.post(
        "/rerank", json={"query": "", "documents": ["x"]}).status_code == 422
    assert client.post(
        "/rerank", json={"query": "q", "documents": []}).status_code == 422


def test_lazy_load_once(monkeypatch):
    calls: list[int] = []

    def loader():
        calls.append(1)
        return _FakeModel()

    monkeypatch.setattr(server, "_load_reranker", loader)
    client = TestClient(server.app)
    payload = {"query": "q", "documents": ["aa"]}
    assert client.post("/rerank", json=payload).status_code == 200
    assert client.post("/rerank", json=payload).status_code == 200
    assert len(calls) == 1


def test_health_reports_loaded_model(monkeypatch):
    monkeypatch.setattr(server, "_load_reranker", lambda: _FakeModel())
    client = TestClient(server.app)
    client.post("/rerank", json={"query": "q", "documents": ["aa"]})
    body = client.get("/health").json()
    assert "rerank" in body["models_loaded"]


class _FakeVec:
    def __init__(self, values):
        self._values = values

    def tolist(self):
        return self._values


class _FakeEmbedder:
    def encode(self, texts, batch_size: int = 16, normalize_embeddings=True):
        return [_FakeVec([0.1, 0.2, 0.3]) for _ in texts]


def test_embed_returns_vectors(monkeypatch):
    monkeypatch.setattr(server, "_load_embedder", lambda: _FakeEmbedder())
    client = TestClient(server.app)
    r = client.post("/embed", json={"texts": ["ένα", "δύο"]})
    assert r.status_code == 200
    body = r.json()
    assert body["dim"] == 3
    assert len(body["vectors"]) == 2
    assert body["vectors"][0] == [0.1, 0.2, 0.3]
    assert "bge" in body["model"]


def test_embed_validation():
    client = TestClient(server.app)
    assert client.post("/embed", json={"texts": []}).status_code == 422
    assert client.post("/embed", json={"texts": ["  "]}).status_code == 422


class _FakeGliner:
    def predict_entities(self, text, labels, threshold=0.5):
        return [
            {"text": "ΔΕΗ", "label": "εταιρεία", "start": 4, "end": 7,
             "score": 0.92},
            {"text": "1.250.000", "label": "ποσό", "start": 20, "end": 29,
             "score": 0.81},
        ]


def test_ner_returns_entities(monkeypatch):
    monkeypatch.setattr(server, "_load_gliner", lambda: _FakeGliner())
    client = TestClient(server.app)
    r = client.post("/ner", json={
        "text": "Η ΔΕΗ προκήρυξε έργο 1.250.000 ευρώ",
        "labels": ["εταιρεία", "ποσό"],
    })
    assert r.status_code == 200
    entities = r.json()["entities"]
    assert len(entities) == 2
    assert entities[0]["label"] == "εταιρεία"
    assert entities[0]["score"] == 0.92


def test_ner_validation():
    client = TestClient(server.app)
    assert client.post(
        "/ner", json={"text": "", "labels": ["x"]}).status_code == 422
    assert client.post(
        "/ner", json={"text": "κείμενο", "labels": []}).status_code == 422
