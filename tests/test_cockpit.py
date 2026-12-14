"""Tests — Cockpit (Γ3) — aggregate με fake DB + fake match_repo."""
from datetime import datetime, timedelta, timezone

import pytest

import backend.api.cockpit as cockpit_api


class FakeCol:
    def __init__(self):
        self.docs: list[dict] = []

    @staticmethod
    def _eq(dv, qv):
        if isinstance(dv, list):
            return qv in dv
        if isinstance(qv, dict) and "$in" in qv:
            return dv in qv["$in"]
        return dv == qv

    async def find_one(self, q=None, projection=None, sort=None, **kw):
        return None

    async def count_documents(self, q=None):
        if not q:
            return len(self.docs)
        return sum(1 for d in self.docs
                   if all(self._eq(d.get(k), v) for k, v in q.items()))

    def find(self, q=None, projection=None, **kw):
        docs = list(self.docs)
        if q:
            docs = [d for d in docs
                    if all(self._eq(d.get(k), v) for k, v in q.items())]
        return FakeCursor(docs)

    def aggregate(self, pipeline):
        docs = list(self.docs)
        for stage in pipeline:
            if "$match" in stage:
                q = stage["$match"]
                docs = [d for d in docs
                        if all(self._eq(d.get(k), v) for k, v in q.items())]
            elif "$group" in stage:
                gid = stage["$group"]["_id"]
                key = gid[1:] if gid.startswith("$") else gid
                groups: dict = {}
                for d in docs:
                    groups[d.get(key)] = groups.get(d.get(key), 0) + 1
                docs = [{"_id": k, "n": v} for k, v in groups.items()]
        return FakeCursor(docs)


class FakeCursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, key, direction=-1):
        return self

    def limit(self, n):
        return self

    def __aiter__(self):
        self._it = iter(self.docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class FakeDB:
    def __init__(self):
        self.cols: dict[str, FakeCol] = {}

    def __getitem__(self, name):
        if name not in self.cols:
            self.cols[name] = FakeCol()
        return self.cols[name]


class FakeUser:
    def __init__(self, uid="u1"):
        self.id = uid


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDB()
    import backend.core.agent.event_ledger as ledger_mod

    monkeypatch.setattr(cockpit_api, "get_db", lambda: fake)
    monkeypatch.setattr(ledger_mod, "get_db", lambda: fake)

    async def _fake_list(*a, **kw):
        return [], 0

    monkeypatch.setattr(cockpit_api.match_repo, "list_for_user", _fake_list)
    return fake


@pytest.mark.asyncio
async def test_cockpit_counts_decisions(fake_db, monkeypatch):
    fake_db["typed_actions"].docs = [
        {"user_id": "u1", "status": "proposed"},
        {"user_id": "u1", "status": "proposed"},
        {"user_id": "u1", "status": "expired"},
    ]
    fake_db["bid_rooms"].docs = [
        {"user_id": "u1", "status": "plan_ready"},
        {"user_id": "u1", "status": "draft"},
    ]

    view = await cockpit_api.cockpit_view(FakeUser())
    assert view["decisions"]["pending_actions"] == 2
    assert view["decisions"]["pending_bid_approvals"] == 1
    assert view["decisions"]["expired_actions"] == 1


@pytest.mark.asyncio
async def test_cockpit_revenue(fake_db, monkeypatch):
    now = datetime.now(timezone.utc)
    fake_db["contract_rooms"].docs = [
        {"user_id": "u1", "status": "active", "value_eur": 10000.0,
         "payments": [{"amount_eur": 4000.0}]},
        {"user_id": "u1", "status": "active", "value_eur": 5000.0,
         "payments": []},
        {"user_id": "u1", "status": "ended", "value_eur": 999.0,
         "payments": []},
        {"user_id": "u1", "status": "active", "guarantees": [
            {"expires_at": now + timedelta(days=30)}]},
    ]

    view = await cockpit_api.cockpit_view(FakeUser())
    assert view["revenue"]["active_contracts"] == 3
    assert view["revenue"]["total_value_eur"] == 15000.0
    assert view["revenue"]["total_paid_eur"] == 4000.0
    assert view["revenue"]["outstanding_eur"] == 11000.0
    assert view["risk"]["guarantees_90d"] == 1


@pytest.mark.asyncio
async def test_cockpit_pipeline_stages(fake_db, monkeypatch):
    fake_db["bid_rooms"].docs = [
        {"user_id": "u1", "status": "submitted"},
        {"user_id": "u1", "status": "submitted"},
        {"user_id": "u1", "status": "won"},
    ]
    view = await cockpit_api.cockpit_view(FakeUser())
    assert view["pipeline"]["bid_rooms"]["submitted"] == 2
    assert view["pipeline"]["bid_rooms"]["won"] == 1
