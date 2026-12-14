"""Tests — Immutable Event Ledger (Φάση Α, Ε1) — unit level, fake DB."""
from datetime import datetime, timedelta, timezone

import pytest

import backend.core.agent.event_ledger as ledger


class FakeCursor:
    def __init__(self, docs: list[dict]):
        self.docs = list(docs)

    def sort(self, key, direction=1):
        self.docs = sorted(self.docs, key=lambda d: d.get(key),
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


class FakeCollection:
    def __init__(self):
        self.docs: list[dict] = []

    def _match(self, q):
        if not q:
            return list(self.docs)
        out = []
        for d in self.docs:
            ok = True
            for k, v in q.items():
                if isinstance(v, dict) and "$gte" in v:
                    dv = d.get(k)
                    gte = v["$gte"]
                    if dv is None:
                        ok = False
                        break
                    try:
                        if dv < gte:
                            ok = False
                            break
                    except TypeError:
                        if str(dv) < str(gte):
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
                docs = sorted(docs, key=lambda d: d.get(key), reverse=direction < 0)
        return docs[0] if docs else None

    async def insert_one(self, doc):
        self.docs.append(dict(doc))
        return type("R", (), {"inserted_id": "fake"})

    def find(self, q=None, projection=None, **kw):
        return FakeCursor(self._match(q))

    async def count_documents(self, q=None):
        return len(self._match(q))

    def aggregate(self, pipeline):
        docs = list(self.docs)
        for stage in pipeline:
            if "$match" in stage:
                docs = self._match(stage["$match"])
            elif "$group" in stage:
                gid = stage["$group"]["_id"]
                key = gid[1:] if gid.startswith("$") else gid
                groups: dict = {}
                for d in docs:
                    groups[d.get(key)] = groups.get(d.get(key), 0) + 1
                docs = [{"_id": k, "n": v} for k, v in groups.items()]
        return FakeCursor(docs)


class FakeDB:
    def __init__(self):
        self._cols: dict[str, FakeCollection] = {}

    def __getitem__(self, name):
        if name not in self._cols:
            self._cols[name] = FakeCollection()
        return self._cols[name]


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDB()
    import backend.db.mongo as mongo_mod

    monkeypatch.setattr(mongo_mod, "get_db", lambda: fake)
    monkeypatch.setattr(ledger, "get_db", lambda: fake)
    return fake


@pytest.mark.asyncio
async def test_fingerprint_deterministic():
    a = ledger._fingerprint("payment", "p:1", ["ADAM1"], {"count": 3})
    b = ledger._fingerprint("payment", "p:1", ["ADAM1"], {"count": 3})
    c = ledger._fingerprint("payment", "p:1", ["ADAM1"], {"count": 4})
    assert a == b
    assert a != c


@pytest.mark.asyncio
async def test_record_event_idempotent(fake_db):
    fp1 = await ledger.record_event(
        event_type="payment", entity="p:test", refs=["ADAM9"], payload={"count": 1})
    fp2 = await ledger.record_event(
        event_type="payment", entity="p:test", refs=["ADAM9"], payload={"count": 1})
    assert fp1 is not None
    assert fp2 is None  # ίδιο γεγονός — δεν ξαναγράφεται


@pytest.mark.asyncio
async def test_events_since_filters(fake_db):
    now = datetime.now(timezone.utc)
    await ledger.record_event(
        event_type="proclamation", entity="p:t1", refs=["ADA1"],
        payload={"stage": "tendered"}, occurred_at=now)
    got = await ledger.events_since(
        now - timedelta(seconds=5), event_type="proclamation")
    assert any(e["entity"] == "p:t1" for e in got)
    got2 = await ledger.events_since(
        now - timedelta(seconds=5), event_type="payment", include_private=True)
    assert all(e["event_type"] == "payment" for e in got2)


@pytest.mark.asyncio
async def test_invalid_type_rejected(fake_db):
    with pytest.raises(ValueError):
        await ledger.record_event(event_type="not_a_type", entity="x")


@pytest.mark.asyncio
async def test_project_events_written_and_idempotent(fake_db):
    project = {
        "key": "p:ledger-test",
        "stage_history": [
            {"stage": "included", "source": "funding_calls", "source_id": "ADA77",
             "date": datetime.now(timezone.utc), "confidence": 1.0},
        ],
        "contracts": [
            {"adam": "24TEST000000001", "contractors": ["ΕΤΑΙΡΕΙΑ ΑΕ"],
             "value_eur": 1000, "computed_expiry": datetime.now(timezone.utc)},
        ],
        "payments": {"count": 2, "total_paid_eur": 500,
                     "last_paid_at": datetime.now(timezone.utc)},
    }
    n1 = await ledger.record_project_events(project)
    n2 = await ledger.record_project_events(project)
    assert n1 == 3  # stage + contract + payment
    assert n2 == 0  # idempotent — τίποτα νέο


@pytest.mark.asyncio
async def test_private_events_hidden_by_default(fake_db):
    now = datetime.now(timezone.utc)
    await ledger.record_event(event_type="payment", entity="p:private",
                              payload={"amount": 100}, occurred_at=now)
    visible = await ledger.events_since(now - timedelta(seconds=5))
    assert all(e.get("event_type") != "payment" for e in visible)
    private = await ledger.events_since(
        now - timedelta(seconds=5), event_type="payment", include_private=True)
    assert any(e.get("entity") == "p:private" for e in private)


@pytest.mark.asyncio
async def test_stats_counts_types(fake_db):
    await ledger.record_event(
        event_type="payment", entity="p:a", refs=[], payload={"count": 1})
    await ledger.record_event(
        event_type="payment", entity="p:b", refs=[], payload={"count": 2})
    stats = await ledger.events_since_stats(ledger.hours_ago(24), include_private=True)
    assert stats.get("payment") == 2


@pytest.mark.asyncio
async def test_ledger_stats_totals(fake_db):
    await ledger.record_event(
        event_type="expiry", entity="p:c", refs=[], payload={})
    out = await ledger.ledger_stats()
    assert out["total"] == 1
    assert out["first_at"] is not None


@pytest.mark.asyncio
async def test_replay_timeline_rebuilds_stages_in_order(fake_db):
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    t1 = datetime(2026, 3, 1, tzinfo=timezone.utc)
    t2 = datetime(2026, 5, 1, tzinfo=timezone.utc)
    await ledger.record_event(event_type="stage_transition", entity="p:r1",
                              refs=["ADA1"], payload={"stage": "funding_call",
                                                       "source": "funding_calls",
                                                       "confidence": 1.0},
                              occurred_at=t0)
    await ledger.record_event(event_type="stage_transition", entity="p:r1",
                              refs=["ADA2"], payload={"stage": "included",
                                                       "source": "funding_calls",
                                                       "confidence": 1.0},
                              occurred_at=t1)
    await ledger.record_event(event_type="stage_transition", entity="p:r1",
                              refs=["PROC1"], payload={"stage": "tendered",
                                                        "source": "tenders",
                                                        "confidence": 1.0},
                              occurred_at=t2)
    timeline = await ledger.replay_timeline("p:r1")
    assert [s["stage"] for s in timeline] == ["funding_call", "included", "tendered"]
    assert timeline[0]["source_id"] == "ADA1"
    assert timeline[2]["source_id"] == "PROC1"


@pytest.mark.asyncio
async def test_compare_replay_vs_rebuild_match(fake_db):
    # live project
    fake_db["projects"].docs.append({
        "key": "p:cmp1",
        "last_seen": datetime(2026, 2, 1, tzinfo=timezone.utc),
        "stage_history": [
            {"stage": "included"}, {"stage": "tendered"}],
    })
    await ledger.record_event(event_type="stage_transition", entity="p:cmp1",
                              refs=["A1"], payload={"stage": "included"},
                              occurred_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    await ledger.record_event(event_type="stage_transition", entity="p:cmp1",
                              refs=["A2"], payload={"stage": "tendered"},
                              occurred_at=datetime(2026, 2, 1, tzinfo=timezone.utc))
    report = await ledger.compare_replay_vs_rebuild(limit=10)
    assert report["checked"] == 1
    assert report["multiset_matched"] == 1
    assert report["ordered_matched"] == 1
    assert report["multiset_rate"] == 1.0
    assert report["mismatches"] == []


@pytest.mark.asyncio
async def test_compare_detects_mismatch(fake_db):
    fake_db["projects"].docs.append({
        "key": "p:cmp2",
        "last_seen": datetime(2026, 2, 1, tzinfo=timezone.utc),
        "stage_history": [
            {"stage": "included"}, {"stage": "tendered"}],
    })
    # replay έχει ΜΟΝΟ included — ασυμφωνία
    await ledger.record_event(event_type="stage_transition", entity="p:cmp2",
                              refs=["A1"], payload={"stage": "included"},
                              occurred_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    report = await ledger.compare_replay_vs_rebuild(limit=10)
    assert report["multiset_matched"] == 0
    assert report["mismatches"] and report["mismatches"][0]["key"] == "p:cmp2"
