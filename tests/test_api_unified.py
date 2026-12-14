"""Tests: ΕΝΙΑΙΟ API key — org key σε events/external + /api/v1/keys org-scoped."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import v1
from backend.deps import OrgContext, api_key_dependency, require_org


def _req(header: str = "X-API-Key", value: str = "ts_TEST"):
    return SimpleNamespace(headers={header: value})


@pytest.mark.asyncio
async def test_org_key_accepted_by_external_auth(monkeypatch):
    from backend.core.agent import api_keys as legacy
    from backend.core.investsense import api_keys as orgkeys

    async def no_legacy(secret, scope):
        return None

    async def fake_peek(db, raw):
        return {"credits": 4000,
                "key": {"org_id": "org1", "prefix": "ts_TEST", "name": "x"}}

    from backend.db import mongo

    monkeypatch.setattr(legacy, "validate_api_key", no_legacy)
    monkeypatch.setattr(orgkeys, "peek_key", fake_peek)
    monkeypatch.setattr(mongo, "get_db", lambda: object())
    doc = await api_key_dependency("read:events", _req())
    assert doc["org_key"] is True
    assert doc["org_id"] == "org1"
    assert "read:events" in doc["scopes"]


@pytest.mark.asyncio
async def test_legacy_key_still_works(monkeypatch):
    from backend.core.agent import api_keys as legacy

    async def legacy_ok(secret, scope):
        return {"user_id": None, "id": "k1", "scopes": [scope]}

    monkeypatch.setattr(legacy, "validate_api_key", legacy_ok)
    doc = await api_key_dependency("read:events",
                                   _req("X-TenderSense-Key", "ts_OLD"))
    assert doc["id"] == "k1"
    assert not doc.get("org_key")


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(v1.router)
    ctx = OrgContext(
        user=SimpleNamespace(id="u1", is_admin=False),
        org={"_id": "org1", "name": "Halden", "status": "active",
             "edition": "advisor", "owner_user_id": "u1"},
        org_id="org1")
    app.dependency_overrides[require_org] = lambda: ctx
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_v1_keys_create_org_scoped(client, monkeypatch):
    from backend.core.investsense import api_keys as orgkeys
    from backend.db import mongo

    async def fake_create(db, org_id, name="default"):
        return {"key": "ts_NEW", "prefix": "ts_NEW", "name": name,
                "credits": 5000}

    monkeypatch.setattr(orgkeys, "create_key", fake_create)
    monkeypatch.setattr(mongo, "get_db", lambda: object())
    r = client.post("/api/v1/keys", json={"name": "erp", "scopes": []})
    assert r.status_code == 201
    d = r.json()
    assert d["secret"] == "ts_NEW"
    assert d["id"] == "ts_NEW"
    assert d["credits"] == 5000


def test_v1_keys_list_org_scoped(client, monkeypatch):
    from backend.core.investsense import api_keys as orgkeys
    from backend.db import mongo

    async def fake_list(db, org_id):
        return [{"prefix": "ts_A", "name": "a", "active": True}]

    class _Col:
        async def find_one(self, q):
            return {"balance": 4321}

    class _DB:
        def __getitem__(self, name):
            return _Col()

    monkeypatch.setattr(orgkeys, "list_keys", fake_list)
    monkeypatch.setattr(v1, "get_db", lambda: _DB())
    r = client.get("/api/v1/keys")
    d = r.json()
    assert d["credits"] == 4321
    assert d["items"][0]["id"] == "ts_A"
    assert d["items"][0]["scopes"] == ["*"]
