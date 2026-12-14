"""Tests — hash chain του ledger (tamper-evident) + verify."""
from datetime import datetime, timezone

import pytest

import backend.core.agent.event_ledger as ledger


class FakeCursor:
    def __init__(self, docs: list[dict]):
        self.docs = list(docs)

    def sort(self, key, direction=1):
        self.docs = sorted(self.docs, key=lambda d: d.get(key) or "",
                           reverse=direction < 0)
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


class FakeCol:
    def __init__(self):
        self.docs: list[dict] = []

    def _match(self, q):
        if not q:
            return list(self.docs)
        out = []
        for d in self.docs:
            ok = True
            for k, v in q.items():
                if isinstance(v, dict) and "$exists" in v:
                    has = k in d
                    if has != v["$exists"]:
                        ok = False
                        break
                elif d.get(k) != v:
                    ok = False
                    break
            if ok:
                out.append(d)
        return out

    async def find_one(self, q=None, projection=None, sort=None, **kw):
        docs = self._match(q)
        if sort and isinstance(sort, (list, tuple)):
            for key, direction in sort:
                docs = sorted(docs, key=lambda d: d.get(key) or "",
                              reverse=direction < 0)
        return docs[0] if docs else None

    async def insert_one(self, doc):
        self.docs.append(dict(doc))
        return type("R", (), {"inserted_id": "fake"})

    def find(self, q=None, projection=None, **kw):
        return FakeCursor(self._match(q))

    async def count_documents(self, q=None):
        return len(self._match(q))


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    col = FakeCol()

    class DB:
        def __getitem__(self, name):
            return col

    monkeypatch.setattr(ledger, "get_db", lambda: DB())
    return col


@pytest.mark.asyncio
async def test_events_form_hash_chain(fake_db):
    now = datetime.now(timezone.utc)
    f1 = await ledger.record_event(
        event_type="proclamation", entity="p:1", source="test", occurred_at=now)
    f2 = await ledger.record_event(
        event_type="contract_signed", entity="p:1", source="test", occurred_at=now)
    assert f1 and f2
    assert fake_db.docs[0]["prev_hash"] == ""          # genesis
    assert fake_db.docs[0]["hash"]
    assert fake_db.docs[1]["prev_hash"] == fake_db.docs[0]["hash"]


@pytest.mark.asyncio
async def test_verify_intact_chain(fake_db):
    now = datetime.now(timezone.utc)
    await ledger.record_event(event_type="proclamation", entity="p:1",
                              source="test", occurred_at=now)
    await ledger.record_event(event_type="payment", entity="p:1",
                              source="test", occurred_at=now)
    report = await ledger.verify_ledger_integrity()
    assert report["intact"] is True
    assert report["chain_events"] == 2


@pytest.mark.asyncio
async def test_verify_detects_tamper(fake_db):
    now = datetime.now(timezone.utc)
    await ledger.record_event(event_type="proclamation", entity="p:1",
                              source="test", occurred_at=now)
    await ledger.record_event(event_type="payment", entity="p:1",
                              source="test", occurred_at=now)
    fake_db.docs[0]["payload"] = {"tampered": True}   # αλλαγή μετά τη γραφή
    report = await ledger.verify_ledger_integrity()
    assert report["intact"] is False
    assert report["broken_at"]


@pytest.mark.asyncio
async def test_verify_skips_pre_chain_events(fake_db):
    # γεγονός γραμμένο ΠΡΙΝ την αλυσίδα (χωρίς hash) δεν σπάει τον έλεγχο
    fake_db.docs.append({
        "event_type": "proclamation", "entity": "p:old",
        "created_at": datetime.now(timezone.utc), "occurred_at": datetime.now(timezone.utc),
        "source": "legacy",
    })
    now = datetime.now(timezone.utc)
    await ledger.record_event(event_type="proclamation", entity="p:1",
                              source="test", occurred_at=now)
    report = await ledger.verify_ledger_integrity()
    assert report["intact"] is True
    assert report["pre_chain_events"] == 1
    assert report["chain_events"] == 1


@pytest.mark.asyncio
async def test_hash_normalizes_timezone_to_utc(fake_db):
    """Το hash ΔΕΝ πρέπει να εξαρτάται από το timezone του occurred_at —
    η Mongo αποθηκεύει UTC και το verify θα έβλεπε άλλο string."""
    from datetime import timedelta

    athens = timezone(timedelta(hours=3))
    # Ίδια στιγμή, δύο διαφορετικά timezone objects
    t_utc = datetime(2026, 1, 10, 9, 0, 0, tzinfo=timezone.utc)
    t_ath = t_utc.astimezone(athens)  # 12:00+03:00 — ΙΔΙΑ στιγμή

    await ledger.record_event(event_type="payment", entity="p:tz1",
                              source="test", occurred_at=t_utc)
    fake_db.docs.clear()  # ξαναρχίζουμε από genesis
    await ledger.record_event(event_type="payment", entity="p:tz1",
                              source="test", occurred_at=t_ath)
    # Ίδιο event (ίδιο fingerprint πεδίο) → τα hash πρέπει να ταιριάζουν
    # σε διαφορετικά fake runs: εδώ ελέγχουμε ότι το stored occurred_at
    # είναι UTC και ότι το verify περνά.
    doc = fake_db.docs[0]
    assert doc["occurred_at"].utcoffset() == timedelta(0)
    report = await ledger.verify_ledger_integrity()
    assert report["intact"] is True
