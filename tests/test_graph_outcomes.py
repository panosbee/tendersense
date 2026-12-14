"""Tests for graph evidence outcome ledger."""
from __future__ import annotations

import pytest

from backend.core.graph.outcomes import add_feedback, readiness


class _Col:
    def __init__(self):
        self.docs = {}

    async def update_one(self, q, upd, upsert=False):
        self.docs[q["_id"]] = upd["$set"]

    async def count_documents(self, q):
        if not q:
            return len(self.docs)
        return sum(1 for d in self.docs.values()
                   if all(d.get(k) == v for k, v in q.items()))


class _DB:
    def __init__(self):
        self.cols = {}

    def __getitem__(self, name):
        return self.cols.setdefault(name, _Col())


@pytest.mark.asyncio
async def test_feedback_is_pending_not_instantly_resolved():
    db = _DB()
    out = await add_feedback(
        db, org_id="org1", user_id="u1", module="preview",
        src="company:094289349", dst="authority:x",
        relation="AWARDED_CONTRACT_TO", verdict="useful")
    assert out["outcome"] == "pending"
    assert out["status"] == "open"
    assert db.cols["graph_prediction_feedback"].docs


@pytest.mark.asyncio
async def test_readiness_reports_needed():
    db = _DB()
    result = await readiness(db)
    assert result["needed"] == 50
    assert result["ready"] is False



@pytest.mark.asyncio
async def test_daily_graph_outcomes_job_resolves_and_reports(monkeypatch):
    import backend.core.crawler.scheduler as sched

    async def fake_record(source, params, action, **kwargs):
        assert source == "graph_outcomes"
        return await action()

    async def fake_resolve(db):
        return {"checked": 2, "hit": 1, "miss": 0, "pending": 1}

    async def fake_ready(db):
        return {"resolved": 1, "needed": 50}

    monkeypatch.setattr(sched, "_record_scheduler_run", fake_record)
    monkeypatch.setattr("backend.core.graph.outcomes.resolve", fake_resolve)
    monkeypatch.setattr("backend.core.graph.outcomes.readiness", fake_ready)
    monkeypatch.setattr("backend.db.mongo.get_db", lambda: object())
    await sched._job_graph_outcomes()



class _LedgerCol:
    def __init__(self):
        self.docs = {}

    async def update_one(self, q, upd, upsert=False):
        doc = self.docs.get(q["_id"], {})
        doc.update(upd.get("$set", {}))
        doc.update(upd.get("$setOnInsert", {}))
        self.docs[q["_id"]] = doc

    async def count_documents(self, q):
        if not q:
            return len(self.docs)
        return sum(1 for d in self.docs.values()
                   if all(d.get(k) == v for k, v in q.items()))


class _LedgerDB:
    def __init__(self):
        self.cols = {}

    def __getitem__(self, name):
        return self.cols.setdefault(name, _LedgerCol())


@pytest.mark.asyncio
async def test_preview_predictions_are_logged_without_duplicates():
    from backend.core.graph.outcomes import (
        ledger_readiness, log_preview_predictions)

    db = _LedgerDB()
    candidates = [
        {"authority": "authority:a", "rank": 1, "band": "high"},
        {"authority": "authority:b", "rank": 2, "band": "medium"},
    ]
    n1 = await log_preview_predictions(
        db, org_id="org1", user_id="u1", company="company:094289349",
        candidates=candidates, model_version="v1")
    n2 = await log_preview_predictions(
        db, org_id="org1", user_id="u1", company="company:094289349",
        candidates=candidates, model_version="v1")
    assert n1 == 2 and n2 == 2
    assert len(db.cols["graph_prediction_ledger"].docs) == 2
    ready = await ledger_readiness(db)
    assert ready["total"] == 2
    assert ready["ready"] is False
