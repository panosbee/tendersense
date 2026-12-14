"""Tests — Module Registry (Φάση Δ1) — fake DB."""
import pytest

import backend.core.agent.modules as mod


class FakeCol:
    def __init__(self):
        self.docs: list[dict] = []

    async def find_one(self, q=None, projection=None, sort=None, **kw):
        for d in self.docs:
            if all(d.get(k) == v for k, v in (q or {}).items()):
                return d
        return None

    async def update_one(self, q, upd, upsert=False, **kw):
        for d in self.docs:
            if all(d.get(k) == v for k, v in q.items()):
                for k, v in (upd.get("$set") or {}).items():
                    d[k] = v
                return type("R", (), {"modified_count": 1, "upserted_id": None})
        from bson import ObjectId

        doc = dict(upd.get("$set") or {})
        doc.setdefault("_id", ObjectId())
        self.docs.append(doc)
        return type("R", (), {"modified_count": 0, "upserted_id": doc["_id"]})

    def find(self, q=None, projection=None, **kw):
        docs = list(self.docs)
        if q:
            docs = [d for d in docs
                    if all(d.get(k) == v for k, v in q.items())]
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
    monkeypatch.setattr(mod, "get_db", lambda: fake)
    return fake


def test_manifest_validation():
    ok = mod.validate_manifest({
        "slug": "expiry-notifier", "name": "Expiry Notifier",
        "actions": [{"action": "NOTIFY_EXPIRY"}],
    })
    assert ok["slug"] == "expiry-notifier"
    assert ok["action_protocol_version"] == mod.CURRENT_PROTOCOL_VERSION
    with pytest.raises(mod.ModuleError):
        mod.validate_manifest({"slug": "bad slug!", "name": "x",
                               "actions": [{"action": "A"}]})
    with pytest.raises(mod.ModuleError):
        mod.validate_manifest({"slug": "ok", "name": "x", "actions": []})
    with pytest.raises(mod.ModuleError):
        mod.validate_manifest({"slug": "ok", "name": "", "actions": [{"action": "A"}]})


@pytest.mark.asyncio
async def test_register_and_list(fake_db):
    doc = await mod.register_module(
        user_id="u1",
        manifest={"slug": "m1", "name": "Module 1",
                  "actions": [{"action": "LOG_DECISION"}]})
    assert doc["slug"] == "m1"
    items = await mod.list_modules()
    assert len(items) == 1
    assert items[0]["enabled"] is True


@pytest.mark.asyncio
async def test_slug_ownership(fake_db):
    await mod.register_module(
        user_id="u1",
        manifest={"slug": "m1", "name": "M", "actions": [{"action": "A"}]})
    with pytest.raises(mod.ModuleError):
        await mod.register_module(
            user_id="u2",
            manifest={"slug": "m1", "name": "M", "actions": [{"action": "A"}]})
    # ο ίδιος ιδιοκτήτης μπορεί να ενημερώσει
    doc = await mod.register_module(
        user_id="u1",
        manifest={"slug": "m1", "name": "M v2", "actions": [{"action": "A"}]})
    assert doc["name"] == "M v2"
