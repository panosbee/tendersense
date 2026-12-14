"""Tests — Webhook Dispatcher (Φάση Β, Β2) — fake DB + fake HTTP."""
from datetime import datetime, timezone

import pytest

import backend.core.agent.event_ledger as ledger
import backend.core.agent.webhooks as wh


class FakeCol:
    def __init__(self):
        self.docs: list[dict] = []

    @staticmethod
    def _eq(doc_val, q_val):
        # mongo $eq σε array field: ταιριάζει αν περιέχει την τιμή
        if isinstance(doc_val, list):
            return q_val in doc_val
        return doc_val == q_val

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
            if str(d.get("_id")) == str(q.get("_id")) and (
                "user_id" not in q or str(d.get("user_id")) == str(q.get("user_id"))):
                changed = False
                for k, v in (upd.get("$set") or {}).items():
                    if d.get(k) != v:
                        d[k] = v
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


class FakeResponse:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(wh, "get_db", lambda: fake)
    monkeypatch.setattr(wh, "_host_is_public", lambda url: True)
    monkeypatch.setattr(ledger, "get_db", lambda: fake)
    return fake


@pytest.mark.asyncio
async def test_dispatch_sends_signed_post(fake_db, monkeypatch):
    captured: dict = {}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, content=None, headers=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["body"] = content
            return FakeResponse(200, "ok")

    monkeypatch.setattr("httpx.AsyncClient", FakeClient)
    reg = await wh.register_webhook(
        user_id="u1", url="https://client.example.com/hook",
        events=["payment.recorded"])
    event = {
        "fingerprint": "fp1", "event_type": "payment.recorded",
        "entity": "p:1", "refs": ["ADAM1"], "payload": {"count": 3},
        "source": "test", "occurred_at": datetime.now(timezone.utc),
    }
    delivered = await wh.dispatch_event(event)
    assert delivered == 1
    assert captured["url"] == "https://client.example.com/hook"
    # replay protection: timestamp + delivery-id κεφαλίδες
    hdr = captured["headers"]
    assert "X-TenderSense-Signature" in hdr
    assert "X-TenderSense-Timestamp" in hdr
    assert "X-TenderSense-Delivery-Id" in hdr
    # υπογραφή καλύπτει timestamp + delivery-id + body
    sig = hdr["X-TenderSense-Signature"]
    assert wh.verify_signature(reg["secret"], hdr["X-TenderSense-Timestamp"],
                               hdr["X-TenderSense-Delivery-Id"],
                               captured["body"], sig)
    # πλαστογραφία timestamp → απορρίπτεται
    assert not wh.verify_signature(reg["secret"], "0",
                                   hdr["X-TenderSense-Delivery-Id"],
                                   captured["body"], sig)
    # delivery audit γράφτηκε
    assert fake_db.cols[wh.DELIVERIES].docs[0]["status"] == "delivered"


@pytest.mark.asyncio
async def test_dispatch_skips_non_matching_events(fake_db, monkeypatch):
    posted: list = []

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, content=None, headers=None):
            posted.append(url)
            return FakeResponse(200)

    monkeypatch.setattr("httpx.AsyncClient", FakeClient)
    await wh.register_webhook(
        user_id="u1", url="https://client.example.com/hook",
        events=["payment.recorded"])
    event = {"fingerprint": "fp2", "event_type": "contract.expiring",
             "entity": "p:1", "refs": [], "payload": {},
             "occurred_at": datetime.now(timezone.utc)}
    delivered = await wh.dispatch_event(event)
    assert delivered == 0
    assert posted == []


@pytest.mark.asyncio
async def test_dispatch_blocks_private_dns_target(fake_db, monkeypatch):
    posted: list = []

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, content=None, headers=None):
            posted.append(url)
            return FakeResponse(200)

    monkeypatch.setattr("httpx.AsyncClient", FakeClient)
    await wh.register_webhook(
        user_id="u1", url="https://rebind.example/hook",
        events=["payment.recorded"])
    monkeypatch.setattr(wh, "_host_is_public", lambda url: False)
    event = {"fingerprint": "fp-private", "event_type": "payment.recorded",
             "entity": "p:1", "refs": [], "payload": {},
             "occurred_at": datetime.now(timezone.utc)}
    delivered = await wh.dispatch_event(event)
    assert delivered == 0
    assert posted == []
    audit = fake_db.cols[wh.DELIVERIES].docs[0]
    assert audit["status"] == "failed"
    assert "private" in audit["last_error"].lower()


@pytest.mark.asyncio
async def test_dispatch_failure_recorded(fake_db, monkeypatch):
    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, content=None, headers=None):
            return FakeResponse(500, "boom")

    monkeypatch.setattr("httpx.AsyncClient", FakeClient)
    await wh.register_webhook(
        user_id="u1", url="https://client.example.com/hook",
        events=["payment.recorded"])
    event = {"fingerprint": "fp3", "event_type": "payment.recorded",
             "entity": "p:1", "refs": [], "payload": {},
             "occurred_at": datetime.now(timezone.utc)}
    delivered = await wh.dispatch_event(event)
    assert delivered == 0
    audit = fake_db.cols[wh.DELIVERIES].docs[0]
    assert audit["status"] == "failed"
    assert audit["last_response_code"] == 500


@pytest.mark.asyncio
async def test_record_event_triggers_dispatch_when_registered(fake_db, monkeypatch):
    posted: list = []

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, content=None, headers=None):
            posted.append(url)
            return FakeResponse(200)

    monkeypatch.setattr("httpx.AsyncClient", FakeClient)
    await wh.register_webhook(
        user_id="u1", url="https://client.example.com/hook",
        events=["stage_transition"])
    fp = await ledger.record_event(
        event_type="stage_transition", entity="e1", payload={"a": 1})
    assert fp is not None
    # dispatch_async → create_task — αφήνουμε έναν κύκλο να τρέξει
    import asyncio

    await asyncio.sleep(0.05)
    assert posted == ["https://client.example.com/hook"]


@pytest.mark.asyncio
async def test_record_event_no_registrations_no_task(fake_db, monkeypatch):
    spy: list = []

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, content=None, headers=None):
            spy.append(url)
            return FakeResponse(200)

    monkeypatch.setattr("httpx.AsyncClient", FakeClient)
    fp = await ledger.record_event(
        event_type="payment", entity="e2", payload={"count": 1})
    assert fp is not None
    import asyncio

    await asyncio.sleep(0.05)
    assert spy == []  # μηδέν registrations → μηδέν κλήσεις

@pytest.mark.asyncio
async def test_private_event_is_org_scoped(fake_db, monkeypatch):
    posted: list = []

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, content=None, headers=None):
            posted.append(url)
            return FakeResponse(200)

    monkeypatch.setattr("httpx.AsyncClient", FakeClient)
    await wh.register_webhook(
        user_id="u1", org_id="org-A", url="https://org-a.example/hook",
        events=["payment"])
    event = {"fingerprint": "fp-org", "event_type": "payment",
             "entity": "contract:1", "refs": [], "payload": {"amount_eur": 10}}
    assert await wh.dispatch_event({**event, "org_id": "org-B"}) == 0
    assert await wh.dispatch_event(event) == 0
    assert await wh.dispatch_event({**event, "org_id": "org-A"}) == 1
    assert posted == ["https://org-a.example/hook"]

