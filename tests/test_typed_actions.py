"""Tests — Typed Action Protocol (Φάση Α, Ε4) — fake DB."""
from datetime import datetime, timedelta, timezone

import pytest

import backend.core.agent.event_ledger as ledger
from backend.core.agent.typed_actions import (
    ActionError,
    approve_action,
    expire_stale,
    list_actions,
    propose_action,
    reject_action,
)


class FakeCol:
    def __init__(self):
        self.docs: list[dict] = []

    async def find_one(self, q=None, projection=None, sort=None, **kw):
        for d in self.docs:
            ok = True
            for k, v in (q or {}).items():
                if k == "_id":
                    if str(d.get("_id")) != str(v):
                        ok = False
                        break
                elif d.get(k) != v:
                    ok = False
                    break
            if ok:
                return d
        return None

    async def insert_one(self, doc):
        from bson import ObjectId

        doc = dict(doc)
        doc["_id"] = ObjectId()
        self.docs.append(doc)
        return type("R", (), {"inserted_id": doc["_id"]})

    async def update_one(self, q, upd):
        for d in self.docs:
            if str(d.get("_id")) == str(q.get("_id")):
                for k, v in (upd.get("$set") or {}).items():
                    d[k] = v
                return type("R", (), {"modified_count": 1})
        return type("R", (), {"modified_count": 0})

    async def update_many(self, q, upd):
        n = 0
        for d in self.docs:
            if d.get("status") == q.get("status") and d.get("expires_at") < q["expires_at"]["$lt"]:
                for k, v in (upd.get("$set") or {}).items():
                    d[k] = v
                n += 1
        return type("R", (), {"modified_count": n})

    def find(self, q=None, **kw):
        docs = list(self.docs)
        if q:
            docs = [d for d in docs if all(d.get(k) == v for k, v in q.items())]
        return FakeCursor(docs)


class FakeCursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, key, direction=-1):
        self.docs = sorted(self.docs, key=lambda d: d.get(key), reverse=direction < 0)
        return self

    def limit(self, n):
        self.docs = self.docs[:n]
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


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(ledger, "get_db", lambda: fake)
    import backend.core.agent.typed_actions as ta

    monkeypatch.setattr(ta, "get_db", lambda: fake)
    return fake


UID = "u1"


@pytest.mark.asyncio
async def test_propose_creates_proposed(fake_db):
    doc = await propose_action(
        user_id=UID, action="REQUEST_PRICING_APPROVAL",
        entity="OPP-1", reason="margin low", evidence=["PRICE-1"],
        confidence=0.9)
    assert doc["status"] == "proposed"
    assert doc["requires_human_approval"] is True
    assert doc["id"]
    # ledger event γράφτηκε
    assert fake_db.cols["events"].docs[0]["event_type"] == "typed_action_proposal"


@pytest.mark.asyncio
async def test_propose_unknown_action_rejected(fake_db):
    with pytest.raises(ActionError):
        await propose_action(user_id=UID, action="DO_MAGIC", entity="x", reason="y")


@pytest.mark.asyncio
async def test_approve_flow(fake_db):
    doc = await propose_action(
        user_id=UID, action="REQUEST_BID_APPROVAL", entity="OPP-2", reason="go")
    approved = await approve_action(doc["id"], "alexis", user_id=UID)
    assert approved["status"] == "approved"
    assert approved["approved_by"] == "alexis"
    # double approve → σφάλμα
    with pytest.raises(ActionError):
        await approve_action(doc["id"], "alexis", user_id=UID)


@pytest.mark.asyncio
async def test_ownership_guard(fake_db):
    doc = await propose_action(user_id=UID, action="LOG_DECISION", entity="e", reason="r")
    with pytest.raises(ActionError):
        await approve_action(doc["id"], "x", user_id="OTHER")


@pytest.mark.asyncio
async def test_reject_flow(fake_db):
    doc = await propose_action(user_id=UID, action="LOG_DECISION", entity="e", reason="r")
    rejected = await reject_action(doc["id"], "panos", user_id=UID)
    assert rejected["status"] == "rejected"
    with pytest.raises(ActionError):
        await approve_action(doc["id"], "panos", user_id=UID)


@pytest.mark.asyncio
async def test_expire_stale(fake_db):
    doc = await propose_action(
        user_id=UID, action="LOG_DECISION", entity="e", reason="r",
        expires_in_hours=0)
    fake_db.cols["typed_actions"].docs[0]["expires_at"] = (
        datetime.now(timezone.utc) - timedelta(hours=1))
    n = await expire_stale()
    assert n == 1
    items = await list_actions(UID, status="expired")
    assert len(items) == 1


@pytest.mark.asyncio
async def test_auto_approve_only_non_sensitive(fake_db):
    doc = await propose_action(
        user_id=UID, action="LOG_DECISION", entity="e", reason="r",
        auto_approve=True)
    assert doc["status"] == "approved"  # μη-ευαίσθητη → αυτόματη
    doc2 = await propose_action(
        user_id=UID, action="SUBMIT_OFFER", entity="e", reason="r",
        auto_approve=True)
    assert doc2["status"] == "proposed"  # ευαίσθητη → ΠΟΤΕ αυτόματη
