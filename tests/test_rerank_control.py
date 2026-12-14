"""Regression tests for queue-driven Modal activation."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import backend.core.matching.rerank_control as rc


class _Cursor:
    def __init__(self, count: int, doc: dict | None = None):
        self.count = count
        self.doc = doc

    async def count_documents(self, query: dict) -> int:
        return self.count

    async def find_one(self, *args, **kwargs) -> dict | None:
        return self.doc


class _DB:
    def __init__(self, pending: int, oldest_minutes: int):
        self.pending = _Cursor(
            pending,
            {"added_at": datetime.now(timezone.utc) - timedelta(minutes=oldest_minutes)},
        )
        self.legacy = _Cursor(0)

    def __getitem__(self, name: str) -> _Cursor:
        return self.pending if name == "crawler_pending_tenders" else self.legacy


def _state(path: Path, *, active: bool, idle_minutes: int = 30) -> None:
    path.write_text(
        json.dumps({
            "mode": "auto",
            "active": active,
            "reason": "queue_pressure" if active else "idle_local",
            "idle_since": (
                datetime.now(timezone.utc) - timedelta(minutes=idle_minutes)
            ).isoformat() if active else None,
        }),
        encoding="utf-8",
    )


def test_below_pressure_scales_down_after_idle_window(monkeypatch, tmp_path):
    path = tmp_path / "control.json"
    _state(path, active=True, idle_minutes=30)
    monkeypatch.setattr(rc, "_path", lambda: path)
    monkeypatch.setattr(rc, "_CACHE", None)

    state = asyncio.run(rc.update_from_queue(_DB(pending=168, oldest_minutes=29)))

    assert state["active"] is False
    assert state["reason"] == "idle_scale_down"
    assert state["idle_since"] is None


def test_pressure_reactivates_gpu(monkeypatch, tmp_path):
    path = tmp_path / "control.json"
    _state(path, active=False)
    monkeypatch.setattr(rc, "_path", lambda: path)
    monkeypatch.setattr(rc, "_CACHE", None)

    state = asyncio.run(rc.update_from_queue(_DB(pending=300, oldest_minutes=5)))

    assert state["active"] is True
    assert state["reason"] == "queue_pressure"
    assert state["idle_since"] is None


def test_daily_gpu_budget_stops_auto(monkeypatch, tmp_path):
    path = tmp_path / "control.json"
    now = datetime.now(timezone.utc)
    path.write_text(
        json.dumps({
            "mode": "auto",
            "active": True,
            "reason": "queue_pressure",
            "idle_since": None,
            "gpu_day": now.date().isoformat(),
            "gpu_seconds_today": 0,
            "gpu_active_since": (now - timedelta(hours=3)).isoformat(),
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(rc, "_path", lambda: path)
    monkeypatch.setattr(rc, "_CACHE", None)

    state = asyncio.run(rc.update_from_queue(_DB(pending=300, oldest_minutes=5)))

    assert state["active"] is False
    assert state["reason"] == "daily_budget"
    assert state["gpu_seconds_today"] == 7200
