"""Tests: InvestSense sources framework — upsert/checksum/events/runner."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from bson import ObjectId

from backend.core.investsense.sources import ADAPTERS
from backend.core.investsense.sources import runner, store


class _Cursor:
    def __init__(self, items):
        self._items = list(items)

    def sort(self, *a, **k):
        return self

    def limit(self, n):
        return self

    def __aiter__(self):
        self._it = iter(self._items)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None


def _match(doc, query):
    for k, v in query.items():
        if isinstance(v, dict) and "$ne" in v:
            if doc.get(k) == v["$ne"]:
                return False
        elif doc.get(k) != v:
            return False
    return True


class _Coll:
    def __init__(self):
        self.docs = []

    async def insert_one(self, doc):
        doc.setdefault("_id", ObjectId())
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id=doc["_id"])

    async def find_one(self, query, projection=None, *a, **k):
        for d in self.docs:
            if _match(d, query):
                return dict(d)
        return None

    def find(self, query=None, *a, **k):
        return _Cursor([dict(d) for d in self.docs if _match(d, query or {})])

    async def update_one(self, query, update, upsert=False):
        for d in self.docs:
            if _match(d, query):
                for op, fields in update.items():
                    if op == "$set":
                        d.update(fields)
                    elif op == "$inc":
                        for fk, inc in fields.items():
                            d[fk] = d.get(fk, 0) + inc
                return SimpleNamespace(modified_count=1)
        return SimpleNamespace(modified_count=0)


class _Db:
    def __init__(self):
        self._collections: dict[str, _Coll] = {}

    def __getitem__(self, name):
        return self._collections.setdefault(name, _Coll())


def _patch_events(monkeypatch) -> list[dict]:
    calls: list[dict] = []

    async def fake_record_event(**kw):
        calls.append(kw)
        return "fp"

    import backend.core.agent.event_ledger as ledger
    monkeypatch.setattr(ledger, "record_event", fake_record_event)
    return calls


def _db():
    return _Db()


def test_insert_creates_signal_and_event(monkeypatch):
    db = _db()
    calls = _patch_events(monkeypatch)
    item = {"source_id": "s1", "title": "PPP έργο", "signal_type": "ppp",
            "stage": "announced", "project_key": "PROJ:P:x"}
    stats = asyncio.run(store.upsert_signals(db, "ppp_unit", [item]))
    assert stats == {"inserted": 1, "updated": 0, "unchanged": 0}
    assert len(calls) == 1
    assert calls[0]["event_type"] == "investment_signal_created"
    assert calls[0]["refs"] == ["PROJ:P:x"]


def test_unchanged_emits_nothing(monkeypatch):
    db = _db()
    calls = _patch_events(monkeypatch)
    item = {"source_id": "s1", "title": "PPP έργο", "signal_type": "ppp"}
    asyncio.run(store.upsert_signals(db, "ppp_unit", [item]))
    calls.clear()
    stats = asyncio.run(store.upsert_signals(db, "ppp_unit", [dict(item)]))
    assert stats == {"inserted": 0, "updated": 0, "unchanged": 1}
    assert calls == []  # #56 — καμία αλλαγή, κανένα event


def test_changed_emits_changed_event(monkeypatch):
    db = _db()
    calls = _patch_events(monkeypatch)
    item = {"source_id": "s1", "title": "PPP έργο", "signal_type": "ppp",
            "stage": "announced"}
    asyncio.run(store.upsert_signals(db, "ppp_unit", [item]))
    calls.clear()
    changed = dict(item, stage="tender_preparation")
    stats = asyncio.run(store.upsert_signals(db, "ppp_unit", [changed]))
    assert stats == {"inserted": 0, "updated": 1, "unchanged": 0}
    assert len(calls) == 1
    assert calls[0]["event_type"] == "investment_signal_changed"


def test_investment_event_types_registered():
    from backend.core.agent.event_ledger import EVENT_TYPES

    assert "investment_signal_created" in EVENT_TYPES
    assert "investment_signal_changed" in EVENT_TYPES
    assert "investment_stage_changed" in EVENT_TYPES
    assert "fdi_rule_changed" in EVENT_TYPES


def test_runner_isolates_adapter_failure(monkeypatch):
    db = _db()
    _patch_events(monkeypatch)

    class _Boom:
        SOURCE = "boom"

        async def fetch(self, **kw):
            raise RuntimeError("site down")

        def normalize(self, raw):
            return None

    monkeypatch.setitem(ADAPTERS, "boom", _Boom())
    result = asyncio.run(runner.ingest_source(db, "boom"))
    assert result["status"] == "failed"
    assert "RuntimeError" in result["error"]
    runs = db["invest_ingest_runs"].docs
    assert runs and runs[0]["status"] == "failed"


def test_runner_skips_bad_items(monkeypatch):
    db = _db()
    _patch_events(monkeypatch)

    class _Mixed:
        SOURCE = "mixed"

        async def fetch(self, **kw):
            return [{"ok": True}, {"ok": False}]

        def normalize(self, raw):
            if not raw.get("ok"):
                raise ValueError("bad item")
            return {"source_id": "ok-1", "title": "Καλό", "signal_type": "ppp"}

    monkeypatch.setitem(ADAPTERS, "mixed", _Mixed())
    result = asyncio.run(runner.ingest_source(db, "mixed"))
    assert result["status"] == "ok"
    assert result["stats"]["inserted"] == 1


def test_runner_unknown_source(monkeypatch):
    db = _db()
    result = asyncio.run(runner.ingest_source(db, "nope"))
    assert result["status"] == "unknown_source"
