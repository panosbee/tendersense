"""Tests: InvestSense scheduler job (mount στο APScheduler + λειτουργία)."""
from __future__ import annotations

import asyncio


def test_investsense_job_calls_ingest(monkeypatch):
    from backend.core.crawler import scheduler as sch

    calls: dict = {}

    async def fake_record(name, extra, action, **kw):
        calls["name"] = name
        if callable(action):
            calls["result"] = await action()
        return {"totals": {"inserted": 3}}

    async def fake_ingest_all(db=None, **kw):
        calls["ingest"] = True
        return {"totals": {"inserted": 3}}

    async def fake_backfill(db=None, **kw):
        calls["backfill"] = True
        return {"checked": 0}

    monkeypatch.setattr(sch, "_record_scheduler_run", fake_record)
    import backend.core.investsense.sources.runner as runner
    monkeypatch.setattr(runner, "ingest_all", fake_ingest_all)
    import backend.core.investsense.linking as linking
    monkeypatch.setattr(linking, "backfill_links", fake_backfill)
    import backend.db.mongo as mongo
    monkeypatch.setattr(mongo, "get_db", lambda: object())

    asyncio.run(sch._job_investsense_ingest())
    assert calls["name"] == "investsense_ingest"
    assert calls.get("ingest") is True
    assert calls.get("backfill") is True


def test_investsense_job_never_raises(monkeypatch):
    from backend.core.crawler import scheduler as sch

    async def boom(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(sch, "_record_scheduler_run", boom)
    asyncio.run(sch._job_investsense_ingest())  # δεν σηκώνει
