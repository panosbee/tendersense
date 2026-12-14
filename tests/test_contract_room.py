"""Tests — Contract Room (Φάση Γ2) — fake DB."""
from datetime import datetime, timedelta, timezone

import pytest

import backend.core.agent.bid_room as bid_room_mod
import backend.core.agent.contract_room as cr
import backend.core.agent.event_ledger as ledger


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
    monkeypatch.setattr(cr, "get_db", lambda: fake)
    monkeypatch.setattr(bid_room_mod, "get_db", lambda: fake)
    monkeypatch.setattr(ledger, "get_db", lambda: fake)
    return fake


async def _won_bid_room(fake_db, status="won"):
    return await bid_room_mod.create_bid_room(
        user_id="u1", tender_id="tid1", title="Έργο X",
        authority_name="Δήμος",
        deadline=datetime(2026, 10, 1, tzinfo=timezone.utc))


@pytest.mark.asyncio
async def test_create_from_won_bid_room(fake_db):
    bid = await _won_bid_room(fake_db)
    # γρήγορη μετάβαση στο won μέσω fake status
    fake_db.cols["bid_rooms"].docs[0]["status"] = "won"
    doc = await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])
    assert doc["status"] == "active"
    assert doc["bid_room_id"] == bid["id"]
    # ledger event contract_signed
    assert any(e.get("event_type") == "contract_signed"
               for e in fake_db.cols["events"].docs)


@pytest.mark.asyncio
async def test_create_from_draft_rejected(fake_db):
    bid = await _won_bid_room(fake_db)  # draft
    with pytest.raises(cr.ContractRoomError):
        await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])


@pytest.mark.asyncio
async def test_duplicate_contract_rejected(fake_db):
    bid = await _won_bid_room(fake_db)
    fake_db.cols["bid_rooms"].docs[0]["status"] = "won"
    await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])
    with pytest.raises(cr.ContractRoomError):
        await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])


@pytest.mark.asyncio
async def test_obligations_and_done(fake_db):
    bid = await _won_bid_room(fake_db)
    fake_db.cols["bid_rooms"].docs[0]["status"] = "won"
    doc = await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])
    doc = await cr.add_obligation(
        doc["id"], "u1", "Παραδοτέο Α",
        datetime(2026, 11, 1, tzinfo=timezone.utc))
    assert len(doc["obligations"]) == 1
    oid = doc["obligations"][0]["id"]
    doc = await cr.set_obligation_done(doc["id"], "u1", oid, True)
    assert doc["obligations"][0]["done"] is True
    with pytest.raises(cr.ContractRoomError):
        await cr.set_obligation_done(doc["id"], "u1", "o999", True)


@pytest.mark.asyncio
async def test_payment_writes_ledger_event(fake_db):
    bid = await _won_bid_room(fake_db)
    fake_db.cols["bid_rooms"].docs[0]["status"] = "won"
    doc = await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])
    doc = await cr.add_payment(doc["id"], "u1", 5000.0, invoice_no="INV-1")
    assert len(doc["payments"]) == 1
    assert any(e.get("event_type") == "payment"
               for e in fake_db.cols["events"].docs)
    with pytest.raises(cr.ContractRoomError):
        await cr.add_payment(doc["id"], "u1", -5.0)


@pytest.mark.asyncio
async def test_guarantee_add(fake_db):
    bid = await _won_bid_room(fake_db)
    fake_db.cols["bid_rooms"].docs[0]["status"] = "won"
    doc = await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])
    doc = await cr.add_guarantee(
        doc["id"], "u1", "Καλής εκτέλεσης", 10000.0,
        datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert len(doc["guarantees"]) == 1


@pytest.mark.asyncio
async def test_transition_cycle(fake_db):
    bid = await _won_bid_room(fake_db)
    fake_db.cols["bid_rooms"].docs[0]["status"] = "won"
    doc = await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])
    assert doc["status"] == "active"
    doc = await cr.transition_contract(doc["id"], "u1", "modified")
    assert doc["status"] == "modified"
    doc = await cr.transition_contract(doc["id"], "u1", "active")
    assert doc["status"] == "active"
    doc = await cr.transition_contract(doc["id"], "u1", "expiring")
    assert doc["status"] == "expiring"
    # renewed απαιτεί έγκριση — εδώ approved_by περνιέται πάντα
    doc = await cr.transition_contract(doc["id"], "u1", "renewed",
                                       approved_by="owner1")
    assert doc["status"] == "renewed"


@pytest.mark.asyncio
async def test_invalid_transition_rejected(fake_db):
    bid = await _won_bid_room(fake_db)
    fake_db.cols["bid_rooms"].docs[0]["status"] = "won"
    doc = await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])
    with pytest.raises(cr.ContractRoomError):
        await cr.transition_contract(doc["id"], "u1", "paid")  # δεν υπάρχει


@pytest.mark.asyncio
async def test_ownership_isolation(fake_db):
    bid = await _won_bid_room(fake_db)
    fake_db.cols["bid_rooms"].docs[0]["status"] = "won"
    doc = await cr.create_contract_room(user_id="u1", bid_room_id=bid["id"])
    with pytest.raises(cr.ContractRoomError):
        await cr.get_contract_room(doc["id"], "u2")
