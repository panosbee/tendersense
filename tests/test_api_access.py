"""Tests: API access για ΟΛΟΥΣ τους orgs (edition-agnostic) + host-aware MCP."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.api import api_access, api_v1
from backend.deps import OrgContext, require_org


def _user(uid: str = "u1", admin: bool = False):
    return SimpleNamespace(id=uid, is_admin=admin, license_status="active",
                           license_expires_at=None)


def _org(edition: str = "tender", status: str = "active"):
    return {"_id": "org1", "name": "Nova ICT", "edition": edition,
            "status": status, "owner_user_id": "u1",
            "domains": ["nova.tendersense.gr"]}


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(api_access.router)
    ctx = OrgContext(user=_user(), org=_org(), org_id="org1")
    app.dependency_overrides[require_org] = lambda: ctx
    with TestClient(app) as c:
        yield c, ctx
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_require_org_allows_supplier_edition(monkeypatch):
    async def fake_member(org_id, user_id):
        return True

    from backend.db.repositories import organization_repo

    monkeypatch.setattr(organization_repo, "is_member", fake_member)
    ctx = await require_org(user=_user(), org=_org(edition="tender"))
    assert ctx.org_id == "org1"
    assert ctx.org["edition"] == "tender"


@pytest.mark.asyncio
async def test_require_org_rejects_no_host_and_foreign(monkeypatch):
    with pytest.raises(HTTPException) as e1:
        await require_org(user=_user(), org=None)
    assert e1.value.status_code == 403
    with pytest.raises(HTTPException) as e2:
        await require_org(user=_user(), org=_org(status="suspended"))
    assert e2.value.status_code == 403

    async def not_member(org_id, user_id):
        return False

    from backend.db.repositories import organization_repo

    monkeypatch.setattr(organization_repo, "is_member", not_member)
    with pytest.raises(HTTPException):
        await require_org(user=_user(uid="stranger"), org=_org())


def test_create_key_supplier(client, monkeypatch):
    from backend.core.investsense import api_keys

    async def fake_create(db, org_id, name="default"):
        return {"key": "ts_TEST", "prefix": "ts_TEST", "name": name}

    monkeypatch.setattr(api_keys, "create_key", fake_create)
    c, _ = client
    r = c.post("/api/api-keys", json={"name": "agent"},
               headers={"host": "nova.tendersense.gr"})
    assert r.status_code == 201
    assert r.json()["key"] == "ts_TEST"


def test_list_keys_mcp_url_host_aware(client, monkeypatch):
    from backend.core.investsense import api_keys
    from backend.db import mongo

    async def fake_list(db, org_id):
        return [{"prefix": "ts_TEST", "name": "agent", "active": True}]

    class _Col:
        async def find_one(self, q):
            return {"balance": 4321}

    class _DB:
        def __getitem__(self, name):
            return _Col()

    monkeypatch.setattr(api_keys, "list_keys", fake_list)
    monkeypatch.setattr(mongo, "get_db", lambda: _DB())
    c, _ = client
    r = c.get("/api/api-keys", headers={"host": "nova.tendersense.gr"})
    d = r.json()
    assert d["credits"] == 4321
    assert d["mcp_url"] == "http://nova.tendersense.gr/mcp"
    assert d["org"] == "Nova ICT"


def test_top_up_owner_only(client, monkeypatch):
    from backend.core.investsense import api_keys

    async def fake_top(db, org_id, amount):
        return 5000 + amount

    monkeypatch.setattr(api_keys, "top_up", fake_top)
    c, ctx = client
    r = c.post("/api/api-keys/credits", json={"amount": 10},
               headers={"host": "nova.tendersense.gr"})
    assert r.status_code == 200
    ctx.user.id = "stranger"
    r2 = c.post("/api/api-keys/credits", json={"amount": 10},
                headers={"host": "nova.tendersense.gr"})
    assert r2.status_code == 403


@pytest.fixture
def pub_client(monkeypatch):
    async def fake_org(host):
        if "halden" in (host or ""):
            return {"name": "Halden Capital"}
        return None

    from backend.core import tenancy

    monkeypatch.setattr(tenancy, "resolve_org_by_host", fake_org)
    app = FastAPI()
    app.include_router(api_v1.router)
    with TestClient(app) as c:
        yield c


def test_server_card_host_aware(pub_client):
    r = pub_client.get("/.well-known/mcp/server-card.json",
                       headers={"host": "halden.tendersense.gr"})
    d = r.json()
    assert d["transport"]["url"] == "http://halden.tendersense.gr/mcp"
    assert d["serverInfo"]["organization"] == "Halden Capital"
    assert len(d["tools"]) == 3


def test_server_card_generic_host(pub_client):
    r = pub_client.get("/.well-known/mcp/server-card.json",
                       headers={"host": "tendersense.gr"})
    d = r.json()
    assert d["transport"]["url"] == "http://tendersense.gr/mcp"
    assert "organization" not in d["serverInfo"]


def test_ai_catalog_host_aware(pub_client):
    r = pub_client.get("/.well-known/ai-catalog.json",
                       headers={"host": "halden.tendersense.gr"})
    d = r.json()
    assert d["host"]["identifier"] == "did:web:halden.tendersense.gr"
    assert d["entries"][0]["url"].startswith(
        "http://halden.tendersense.gr/")
