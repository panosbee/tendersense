"""Org-scoped Portfolio Sentinel — watch/feed isolation."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from backend.core.investsense import sentinel_org as so
from backend.core.market_graph.sentinel import build_alert

ORG_A = "org-a"
ORG_B = "org-b"


class _Cur:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    async def to_list(self, n=None):
        return self.docs[:n] if n else self.docs

    def __aiter__(self):
        self._it = iter(self.docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class _Watch:
    def __init__(self):
        self.docs = [
            {"org_id": ORG_A, "vat": "111"},
            {"org_id": ORG_B, "vat": "222"},
        ]

    def find(self, query, projection=None):
        return _Cur([d for d in self.docs if d["org_id"] == query["org_id"]])

    async def update_one(self, query, update, **kwargs):
        self.docs.append({**query, **(update.get("$setOnInsert") or {})})

    async def delete_one(self, query):
        self.docs = [d for d in self.docs if not (
            d["org_id"] == query["org_id"] and d["vat"] == query["vat"])]


class _Companies:
    def find(self, query, projection=None):
        wanted = query.get("vat", {}).get("$in", [])
        rows = [
            {"vat": "111", "name": "A", "cpv2_name": "IT"},
            {"vat": "222", "name": "B", "cpv2_name": "Energy"},
        ]
        return _Cur([r for r in rows if r["vat"] in wanted])


class _Alerts:
    def __init__(self):
        self.docs = [
            {"org_id": ORG_A, "vat": "111", "dedup_key": "x",
             "seen": False, "created_at": datetime.now(UTC)},
            {"org_id": ORG_B, "vat": "222", "dedup_key": "y",
             "seen": False, "created_at": datetime.now(UTC)},
        ]

    def find(self, query, projection=None):
        return _Cur([
            d for d in self.docs
            if d["org_id"] == query["org_id"]
            and d["vat"] in query["vat"]["$in"]
        ])

    async def delete_many(self, query):
        self.docs = [d for d in self.docs if not (
            d["org_id"] == query["org_id"] and d["vat"] == query["vat"])]

    async def update_many(self, query, update):
        n = 0
        for d in self.docs:
            if d["org_id"] == query["org_id"] and d["seen"] is False:
                d["seen"] = True
                n += 1
        return type("R", (), {"modified_count": n})()


class _State:
    async def find_one(self, query):
        return None

    async def update_one(self, query, update, **kwargs):
        return None

    async def delete_one(self, query):
        return None


class _DB(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


def _db():
    return _DB({
        so.WATCH: _Watch(),
        "market_companies": _Companies(),
        so.ALERTS: _Alerts(),
        so.ORG_STATE: _State(),
        so.COMPANY_STATE: _State(),
    })


def test_build_alert_adds_org_scope() -> None:
    alert = build_alert(
        vat="111", company="A", sig={"kind": "activity_drop"},
        now=datetime.now(UTC), org_id=ORG_A)
    assert alert["org_id"] == ORG_A
    assert alert["seen"] is False
    assert "org" not in alert["dedup_key"]


def test_feed_is_org_scoped() -> None:
    out = asyncio.run(so.feed(_db(), ORG_A))
    assert [m["vat"] for m in out["monitored"]] == ["111"]
    assert len(out["alerts"]) == 1
    assert out["alerts"][0]["org_id"] == ORG_A
    assert out["unread"] == 1


def test_remove_watch_removes_only_that_org() -> None:
    db = _db()
    asyncio.run(so.remove_watch(db, ORG_A, "111"))
    assert asyncio.run(so.watch_vats(db, ORG_A)) == []
    assert asyncio.run(so.watch_vats(db, ORG_B)) == ["222"]
    assert len(db[so.ALERTS].docs) == 1
    assert db[so.ALERTS].docs[0]["org_id"] == ORG_B


def test_mark_seen_only_org() -> None:
    db = _db()
    marked = asyncio.run(so.mark_seen(db, ORG_A))
    assert marked == 1
    assert db[so.ALERTS].docs[0]["seen"] is True
    assert db[so.ALERTS].docs[1]["seen"] is False
