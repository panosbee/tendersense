"""Tests: admin provision endpoint — validation + subprocess flow."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import admin_organizations as admin_orgs
from backend.deps import require_admin

ORG_ID = "6ac28914dc243d4b9765f87c"


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(admin_orgs.router)
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(
        is_admin=True)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_provision_rejects_foreign_domain(monkeypatch, client):
    async def fake_find(oid):
        return {"_id": oid, "domains": ["halden.tendersense.gr"]}

    monkeypatch.setattr(admin_orgs.org_repo, "find_by_id", fake_find)
    r = client.post(f"/api/admin/organizations/{ORG_ID}/provision",
                    json={"domain": "evil.example.com"})
    assert r.status_code == 422


def test_provision_runs_script(monkeypatch, client):
    async def fake_find(oid):
        return {"_id": oid, "domains": ["halden.tendersense.gr"]}

    monkeypatch.setattr(admin_orgs.org_repo, "find_by_id", fake_find)

    class _FakeProc:
        returncode = 0

        async def communicate(self):
            return b"certbot ok\nverify 200", None

    async def fake_exec(*args, **kw):
        assert "provision_org.py" in args[1]
        assert args[2] == "halden.tendersense.gr"
        return _FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    r = client.post(f"/api/admin/organizations/{ORG_ID}/provision",
                    json={"domain": "halden.tendersense.gr"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "certbot ok" in body["output"]


def test_provision_unknown_org(monkeypatch, client):
    async def fake_find(oid):
        return None

    monkeypatch.setattr(admin_orgs.org_repo, "find_by_id", fake_find)
    r = client.post(f"/api/admin/organizations/{ORG_ID}/provision",
                    json={"domain": "halden.tendersense.gr"})
    assert r.status_code == 404


def test_provision_timeout(monkeypatch, client):
    async def fake_find(oid):
        return {"_id": oid, "domains": ["halden.tendersense.gr"]}

    monkeypatch.setattr(admin_orgs.org_repo, "find_by_id", fake_find)

    class _SlowProc:
        returncode = None
        killed = False

        async def communicate(self):
            await asyncio.sleep(3600)

        def kill(self):
            self.killed = True

    async def fake_exec(*args, **kw):
        return _SlowProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(asyncio, "wait_for", _timeout_wait)
    r = client.post(f"/api/admin/organizations/{ORG_ID}/provision",
                    json={"domain": "halden.tendersense.gr"})
    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert "timeout" in r.json()["output"]


async def _timeout_wait(coro, timeout):
    coro.close()
    raise asyncio.TimeoutError()
