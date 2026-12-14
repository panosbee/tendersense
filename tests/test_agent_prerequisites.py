"""Tests για single-flight prerequisites (OOM guard)."""
from __future__ import annotations

import asyncio

from bson import ObjectId

import backend.core.agents.service as svc


def test_ensure_prerequisite_cache_hit(monkeypatch):
    async def fake_get(*args, **kwargs):
        return {"status": "completed", "payload": {"x": 1}}

    monkeypatch.setattr(svc, "_get_completed_report", fake_get)
    called: list[int] = []

    async def factory():
        called.append(1)
        return {"status": "completed"}

    out = asyncio.run(
        svc._ensure_prerequisite(ObjectId(), "tender_analyzer", None, factory)
    )
    assert out["status"] == "completed"
    assert not called


def test_ensure_prerequisite_waits_for_running(monkeypatch):
    calls = {"n": 0}

    async def fake_get(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] >= 2:
            return {"status": "completed"}
        return None

    monkeypatch.setattr(svc, "_get_completed_report", fake_get)

    async def factory():
        return {"status": "running", "running_elsewhere": True}

    out = asyncio.run(
        svc._ensure_prerequisite(
            ObjectId(), "tender_analyzer", None, factory, timeout_sec=5
        )
    )
    assert out["status"] == "completed"


def test_ensure_prerequisite_timeout(monkeypatch):
    async def fake_get(*args, **kwargs):
        return None

    async def factory():
        return {"status": "running"}

    monkeypatch.setattr(svc, "_get_completed_report", fake_get)
    try:
        asyncio.run(
            svc._ensure_prerequisite(
                ObjectId(), "tender_analyzer", None, factory, timeout_sec=0.01
            )
        )
    except RuntimeError as exc:
        assert "δεν ολοκληρώθηκε" in str(exc)
    else:
        raise AssertionError("expected timeout error")


def test_ensure_prerequisite_failure_raises(monkeypatch):
    async def fake_get(*args, **kwargs):
        return None

    async def factory():
        return {"status": "failed", "error": "boom"}

    monkeypatch.setattr(svc, "_get_completed_report", fake_get)
    try:
        asyncio.run(
            svc._ensure_prerequisite(
                ObjectId(), "tender_analyzer", None, factory, timeout_sec=1
            )
        )
    except RuntimeError as exc:
        assert "boom" in str(exc)
    else:
        raise AssertionError("expected failure error")
