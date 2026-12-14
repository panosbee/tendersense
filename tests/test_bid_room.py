"""Tests — Bid Room (Φάση Γ1) — fake DB."""
from datetime import datetime, timedelta, timezone

import pytest

import backend.core.agent.bid_room as br
import backend.core.agent.event_ledger as ledger
from backend.core.agent.state_machines import BID_ROOM, TransitionError


class FakeCol:
    def __init__(self):
        self.docs: list[dict] = []

    @staticmethod
    def _eq(dv, qv):
        if isinstance(dv, list):
            return qv in dv
        if isinstance(qv, dict) and "$ne" in qv:
            return dv != qv["$ne"]
        return dv == qv

    async def find_one(self, q=None, projection=None, sort=None, **kw):
        for d in self.docs:
            if all(self._eq(d.get(k), v) for k, v in (q or {}).items()):
                return d
        return None

    async def insert_one(self, doc):
        from bson import ObjectId

        doc = dict(doc)
        doc.setdefault("_id", ObjectId())
        self.docs.append(doc)
        return type("R", (), {"inserted_id": doc["_id"]})

    async def update_one(self, q, upd):
        for d in self.docs:
            if str(d.get("_id")) == str(q.get("_id")):
                changed = False
                for k, v in (upd.get("$set") or {}).items():
                    if d.get(k) != v:
                        d[k] = v
                        changed = True
                for k, v in (upd.get("$push") or {}).items():
                    d.setdefault(k, []).append(v)
                    changed = True
                return type("R", (), {"modified_count": 1 if changed else 0})
        return type("R", (), {"modified_count": 0})

    async def count_documents(self, q=None):
        if not q:
            return len(self.docs)
        return sum(1 for d in self.docs
                   if all(self._eq(d.get(k), v) for k, v in q.items()))

    def find(self, q=None, **kw):
        docs = list(self.docs)
        if q:
            docs = [d for d in docs
                    if all(self._eq(d.get(k), v) for k, v in q.items())]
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


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(br, "get_db", lambda: fake)
    monkeypatch.setattr(ledger, "get_db", lambda: fake)
    return fake


DEADLINE = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)


def test_workback_dates_are_before_deadline():
    tasks = br.build_workback(DEADLINE)
    assert len(tasks) == 6
    for t in tasks:
        assert t["due_at"] <= DEADLINE
    # πρώτη εργασία νωρίτερα από την τελευταία
    assert tasks[0]["due_at"] < tasks[-1]["due_at"]


@pytest.mark.asyncio
async def test_create_bid_room(fake_db):
    doc = await br.create_bid_room(
        user_id="u1", tender_id="tid1", title="Έργο X",
        authority_name="Δήμος", deadline=DEADLINE)
    assert doc["status"] == "draft"
    assert len(doc["workback"]) == 6
    assert doc["id"]


@pytest.mark.asyncio
async def test_duplicate_bid_room_rejected(fake_db):
    await br.create_bid_room(
        user_id="u1", tender_id="tid1", title="X",
        authority_name="Δ", deadline=DEADLINE)
    with pytest.raises(br.BidRoomError):
        await br.create_bid_room(
            user_id="u1", tender_id="tid1", title="X",
            authority_name="Δ", deadline=DEADLINE)


@pytest.mark.asyncio
async def test_task_dependencies(fake_db):
    doc = await br.create_bid_room(
        user_id="u1", tender_id="t", title="X", authority_name="Δ",
        deadline=DEADLINE)
    # t2 εξαρτάται από t1 — δεν ολοκληρώνεται πρώτα
    with pytest.raises(br.BidRoomError):
        await br.set_task_done(doc["id"], "u1", "t2", True)
    doc = await br.set_task_done(doc["id"], "u1", "t1", True)
    assert doc["workback"][0]["done"] is True
    doc = await br.set_task_done(doc["id"], "u1", "t2", True)
    assert doc["workback"][1]["done"] is True


@pytest.mark.asyncio
async def test_transition_path_with_approvals(fake_db):
    doc = await br.create_bid_room(
        user_id="u1", tender_id="t", title="X", authority_name="Δ",
        deadline=DEADLINE)
    assert doc["status"] == "draft"
    doc = await br.transition_bid_room(doc["id"], "u1", "team_assembled")
    assert doc["status"] == "team_assembled"
    doc = await br.transition_bid_room(doc["id"], "u1", "plan_ready")
    assert doc["status"] == "plan_ready"
    # approved απαιτεί έγκριση — εδώ approved_by περνιέται πάντα
    doc = await br.transition_bid_room(doc["id"], "u1", "approved",
                                       approved_by="owner1")
    assert doc["status"] == "approved"


@pytest.mark.asyncio
async def test_invalid_transition_rejected(fake_db):
    doc = await br.create_bid_room(
        user_id="u1", tender_id="t", title="X", authority_name="Δ",
        deadline=DEADLINE)
    with pytest.raises(br.BidRoomError):
        await br.transition_bid_room(doc["id"], "u1", "submitted")  # πηδάει στάδια


@pytest.mark.asyncio
async def test_transition_writes_ledger_event(fake_db):
    doc = await br.create_bid_room(
        user_id="u1", tender_id="t", title="X", authority_name="Δ",
        deadline=DEADLINE)
    await br.transition_bid_room(doc["id"], "u1", "team_assembled")
    events = fake_db.cols["events"].docs
    assert any(e.get("entity") == f"bidroom:{doc['id']}" for e in events)


@pytest.mark.asyncio
async def test_ownership_isolation(fake_db):
    doc = await br.create_bid_room(
        user_id="u1", tender_id="t", title="X", authority_name="Δ",
        deadline=DEADLINE)
    with pytest.raises(br.BidRoomError):
        await br.get_bid_room(doc["id"], "u2")


@pytest.mark.asyncio
async def test_state_machine_bid_room_guards():
    with pytest.raises(TransitionError):
        BID_ROOM.validate("submitted", "edited")  # frozen μετά υποβολή
    with pytest.raises(TransitionError):
        BID_ROOM.validate("approved", "submitted")  # θέλει έγκριση
    assert BID_ROOM.validate("approved", "submitted", approved_by="o").to_stage == "submitted"
