"""Tests: module action proposals — no direct execution, org + human gate."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.core.agent.modules as modules
import backend.core.agent.typed_actions as typed_actions
from backend.api import v1


@pytest.fixture
def key():
    return {"org_key": True, "org_id": "org1",
            "key": {"prefix": "ts_TEST"}, "scopes": ["write:actions"]}


@pytest.fixture
def module():
    return {"slug": "expiry-notifier", "user_id": "u1", "version": "1.2.0",
            "enabled": True,
            "actions": [{"action": "NOTIFY_EXPIRY",
                         "description": "Notify owner"}]}


@pytest.mark.asyncio
async def test_module_action_proposes_typed_action(monkeypatch, key, module):
    calls = {}

    async def fake_module(slug, enabled_only=True):
        return module

    async def fake_member(org_id, user_id):
        calls["member"] = (org_id, user_id)
        return True

    async def fake_propose(**kwargs):
        calls["propose"] = kwargs
        return {"id": "a1", "status": "proposed"}

    from backend.db.repositories import organization_repo

    monkeypatch.setattr(modules, "get_module", fake_module)
    monkeypatch.setattr(organization_repo, "is_member", fake_member)
    monkeypatch.setattr(typed_actions, "propose_action", fake_propose)

    doc = await modules.propose_module_action(
        key=key, slug="expiry-notifier", action="NOTIFY_EXPIRY",
        entity="contract-1", reason="expires in 7 days",
        evidence=["DOC-1"], confidence=0.8,
        context={"contract_id": "contract-1"})

    assert doc["status"] == "proposed"
    p = calls["propose"]
    assert p["action"] == "MODULE_ACTION"
    assert p["user_id"] == "u1"
    assert p["org_id"] == "org1"
    assert p["payload"]["module_slug"] == "expiry-notifier"
    assert p["payload"]["module_action"] == "NOTIFY_EXPIRY"
    assert p["payload"]["context"] == {"contract_id": "contract-1"}
    assert p["payload"]["api_key_prefix"] == "ts_TEST"


@pytest.mark.asyncio
async def test_module_action_rejects_legacy_key(key, module):
    with pytest.raises(modules.ModuleForbidden):
        await modules.propose_module_action(
            key={"user_id": "u1"}, slug="expiry-notifier",
            action="NOTIFY_EXPIRY", entity="c1", reason="r")


@pytest.mark.asyncio
async def test_module_action_rejects_unowned_action(monkeypatch, key, module):
    async def fake_module(slug, enabled_only=True):
        return module

    monkeypatch.setattr(modules, "get_module", fake_module)
    with pytest.raises(modules.ModuleNotFound):
        await modules.propose_module_action(
            key=key, slug="expiry-notifier", action="DELETE_EVERYTHING",
            entity="c1", reason="r")


@pytest.mark.asyncio
async def test_module_action_rejects_cross_org_owner(monkeypatch, key, module):
    async def fake_module(slug, enabled_only=True):
        return module

    async def fake_member(org_id, user_id):
        return False

    from backend.db.repositories import organization_repo

    monkeypatch.setattr(modules, "get_module", fake_module)
    monkeypatch.setattr(organization_repo, "is_member", fake_member)
    with pytest.raises(modules.ModuleForbidden):
        await modules.propose_module_action(
            key=key, slug="expiry-notifier", action="NOTIFY_EXPIRY",
            entity="c1", reason="r")


@pytest.mark.asyncio
async def test_module_action_rejects_oversized_context(monkeypatch, key, module):
    async def fake_module(slug, enabled_only=True):
        return module

    async def fake_member(org_id, user_id):
        return True

    from backend.db.repositories import organization_repo

    monkeypatch.setattr(modules, "get_module", fake_module)
    monkeypatch.setattr(organization_repo, "is_member", fake_member)
    with pytest.raises(modules.ModuleError):
        await modules.propose_module_action(
            key=key, slug="expiry-notifier", action="NOTIFY_EXPIRY",
            entity="c1", reason="r", context={"blob": "x" * 21_000})


@pytest.fixture
def client(key):
    app = FastAPI()
    app.include_router(v1.router)
    app.dependency_overrides[v1._require_write_actions] = lambda: key
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_endpoint_returns_202_proposal(client, monkeypatch):
    async def fake_propose(**kwargs):
        return {"id": "a1", "status": "proposed"}

    monkeypatch.setattr(modules, "propose_module_action", fake_propose)
    r = client.post(
        "/api/v1/modules/expiry-notifier/actions/NOTIFY_EXPIRY",
        json={"entity": "contract-1", "reason": "expires",
              "evidence": ["DOC-1"], "context": {"x": 1}})
    assert r.status_code == 202
    body = r.json()
    assert body["accepted"] is True
    assert body["status"] == "proposed"
    assert body["action_id"] == "a1"


def test_endpoint_missing_module_returns_404(client, monkeypatch):
    async def fake_module(slug, enabled_only=True):
        return None

    monkeypatch.setattr(modules, "get_module", fake_module)
    r = client.post(
        "/api/v1/modules/unknown/actions/NOTIFY_EXPIRY",
        json={"entity": "c1", "reason": "r"})
    assert r.status_code == 404


def test_endpoint_missing_scope_is_401_without_key():
    app = FastAPI()
    app.include_router(v1.router)
    with TestClient(app) as c:
        r = c.post(
            "/api/v1/modules/expiry-notifier/actions/NOTIFY_EXPIRY",
            json={"entity": "c1", "reason": "r"})
    assert r.status_code == 401
