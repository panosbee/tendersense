"""Internal weekly graph model-health report."""
from __future__ import annotations

import asyncio

import backend.core.graph.health as health


class _Agg:
    async def to_list(self, *args, **kwargs):
        return []


class _Col:
    def __init__(self):
        self.inserted = []

    async def find_one(self, *args, **kwargs):
        return None

    def aggregate(self, *args, **kwargs):
        return _Agg()

    async def insert_one(self, doc):
        self.inserted.append(doc)

    async def count_documents(self, q):
        return 0


class _DB:
    def __init__(self):
        self.cols = {}

    def __getitem__(self, name):
        return self.cols.setdefault(name, _Col())


def test_health_report_exposes_blockers(monkeypatch):
    async def fake_active(db):
        return {
            "version": "v1", "status": "validated_experimental",
            "production_ready": False,
            "validation": {
                "production_gate": {"passed": False, "reason": "incomplete"},
                "validation_gate": {"passed": True},
            },
        }

    async def fake_feedback(db):
        return {"total": 0, "resolved": 0, "hits": 0, "needed": 50, "ready": False}

    async def fake_ledger(db):
        return {"total": 0, "resolved": 0, "hits": 0, "needed": 50, "ready": False}

    monkeypatch.setattr(health, "load_active_model", fake_active)
    monkeypatch.setattr(health, "readiness", fake_feedback)
    monkeypatch.setattr(health, "ledger_readiness", fake_ledger)
    db = _DB()
    out = asyncio.run(health.build_health_report(db, persist=True))
    assert out["status"] == "red"
    assert out["active_model"]["version"] == "v1"
    assert "production_ready_false" in out["alerts"]
    assert "feedback_outcomes_below_threshold" in out["alerts"]
    assert out["promotion"]["allowed"] is False
    assert db.cols["graph_model_health_reports"].inserted
