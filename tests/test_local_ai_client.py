"""Tests για τον local AI client (fail-soft συμπεριφορά)."""
from __future__ import annotations

from backend.core.local_ai import client


class _FakeResp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http error")

    def json(self):
        return self._payload


class _FakeHttpClient:
    def __init__(self, post_payload=None, get_payload=None, fail=False):
        self.post_payload = post_payload
        self.get_payload = get_payload
        self.fail = fail

    def post(self, path, json=None, **kw):  # noqa: ANN001, A002
        if self.fail:
            raise ConnectionError("service down")
        return _FakeResp(self.post_payload)

    def get(self, path, **kw):  # noqa: ANN001
        if self.fail:
            raise ConnectionError("service down")
        return _FakeResp(self.get_payload)


def test_embed_ok(monkeypatch):
    monkeypatch.setattr(
        client, "_get_client",
        lambda: _FakeHttpClient(post_payload={"vectors": [[0.1, 0.2]]}))
    assert client.service_embed(["x"]) == [[0.1, 0.2]]


def test_embed_fail_soft(monkeypatch):
    monkeypatch.setattr(client, "_get_client",
                        lambda: _FakeHttpClient(fail=True))
    assert client.service_embed(["x"]) is None


def test_embed_empty_input(monkeypatch):
    assert client.service_embed([]) == []


def test_ner_ok(monkeypatch):
    payload = {"entities": [{"text": "ΔΕΗ", "label": "εταιρεία",
                             "start": 0, "end": 3, "score": 0.9}]}
    monkeypatch.setattr(client, "_get_client",
                        lambda: _FakeHttpClient(post_payload=payload))
    out = client.service_ner("ΔΕΗ", ["εταιρεία"])
    assert out and out[0]["label"] == "εταιρεία"


def test_ner_fail_soft(monkeypatch):
    monkeypatch.setattr(client, "_get_client",
                        lambda: _FakeHttpClient(fail=True))
    assert client.service_ner("κείμενο", ["ποσό"]) is None
    assert client.service_ner("", ["ποσό"]) == []


def test_health_ok_and_fail(monkeypatch):
    monkeypatch.setattr(
        client, "_get_client",
        lambda: _FakeHttpClient(get_payload={"status": "ok"}))
    assert client.service_health() == {"status": "ok"}
    monkeypatch.setattr(client, "_get_client",
                        lambda: _FakeHttpClient(fail=True))
    assert client.service_health() is None
