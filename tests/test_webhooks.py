"""Tests — Webhooks (Φάση Β, Β1) — registry + υπογραφή, fake DB."""
import pytest

import backend.core.agent.webhooks as wh


class FakeCol:
    def __init__(self):
        self.docs: list[dict] = []

    async def find_one(self, q=None, projection=None, sort=None, **kw):
        for d in self.docs:
            if all(d.get(k) == v for k, v in (q or {}).items()):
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
            if str(d.get("_id")) != str(q.get("_id")):
                continue
            if "user_id" in q and str(d.get("user_id")) != str(q.get("user_id")):
                continue
            if "active" in q and d.get("active") != q.get("active"):
                continue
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
                   if all(d.get(k) == v for k, v in q.items()))

    def find(self, q=None, **kw):
        docs = list(self.docs)
        if q:
            docs = [d for d in docs if all(d.get(k) == v for k, v in q.items())]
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
    monkeypatch.setattr(wh, "get_db", lambda: fake)
    monkeypatch.setattr(wh, "_host_is_public", lambda url: True)
    return fake


def test_sign_and_verify():
    secret = "s3cr3t"
    body = b'{"event":"payment.recorded"}'
    ts = "1757400000"
    did = "abc123"
    sig = wh.sign_payload(secret, ts, did, body)
    assert wh.verify_signature(secret, ts, did, body, sig) is True
    assert wh.verify_signature("wrong", ts, did, body, sig) is False
    assert wh.verify_signature(secret, ts, did, b"other", sig) is False
    # replay protection: άλλο timestamp ή delivery-id → άλλη υπογραφή
    assert wh.verify_signature(secret, "1757400001", did, body, sig) is False
    assert wh.verify_signature(secret, ts, "other", body, sig) is False


def test_url_validation():
    with pytest.raises(wh.WebhookError):
        wh._validate_url("ftp://x")
    assert wh._validate_url("https://public.example.com/hook").startswith("https://")
    with pytest.raises(wh.WebhookError):
        wh._validate_url("http://public.example.com/hook")
    with pytest.raises(wh.WebhookError):
        wh._validate_url("http://127.0.0.1:9000/hook")
    with pytest.raises(wh.WebhookError):
        wh._validate_url("https://127.0.0.1/hook")
    with pytest.raises(wh.WebhookError):
        wh._validate_url("https://[::1]/hook")
    with pytest.raises(wh.WebhookError):
        wh._validate_url("https://localhost/hook")


@pytest.mark.asyncio
async def test_register_and_list(fake_db):
    doc = await wh.register_webhook(
        user_id="u1", url="https://client.example.com/hook",
        events=["payment.recorded", "bogus.event", "contract.expiring"])
    assert doc["events"] == ["contract.expiring", "payment.recorded"]  # μόνο έγκυρα + sorted
    assert doc["secret"]
    items = await wh.list_registrations("u1")
    assert len(items) == 1
    assert items[0]["url"] == "https://client.example.com/hook"


@pytest.mark.asyncio
async def test_duplicate_url_rejected(fake_db):
    await wh.register_webhook(
        user_id="u1", url="https://client.example.com/hook",
        events=["payment.recorded"])
    with pytest.raises(wh.WebhookError):
        await wh.register_webhook(
            user_id="u1", url="https://client.example.com/hook",
            events=["payment.recorded"])


@pytest.mark.asyncio
async def test_max_registrations(fake_db):
    for i in range(wh.MAX_REGISTRATIONS_PER_USER):
        await wh.register_webhook(
            user_id="u1", url=f"https://c{i}.example.com/hook",
            events=["payment.recorded"])
    with pytest.raises(wh.WebhookError):
        await wh.register_webhook(
            user_id="u1", url="https://overflow.example.com/hook",
            events=["payment.recorded"])


@pytest.mark.asyncio
async def test_deactivate(fake_db):
    doc = await wh.register_webhook(
        user_id="u1", url="https://client.example.com/hook",
        events=["payment.recorded"])
    ok = await wh.deactivate_webhook(doc["id"], "u1")
    assert ok is True
    # δεύτερη φορά — ήδη ανενεργό
    ok2 = await wh.deactivate_webhook(doc["id"], "u1")
    assert ok2 is False


@pytest.mark.asyncio
async def test_deactivate_wrong_owner(fake_db):
    doc = await wh.register_webhook(
        user_id="u1", url="https://client.example.com/hook",
        events=["payment.recorded"])
    ok = await wh.deactivate_webhook(doc["id"], "u2")
    assert ok is False

@pytest.mark.asyncio
async def test_private_events_require_org(fake_db):
    with pytest.raises(wh.WebhookError):
        await wh.register_webhook(
            user_id="u1", url="https://client.example.com/hook",
            events=["payment"])

