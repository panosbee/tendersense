"""Tests: /api/public/org-context — ΜΟΝΟ slug/name/edition (μηδέν leak)."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.public import router


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_org_context_org_host(monkeypatch, client):
    import backend.core.tenancy as tenancy

    async def fake(host):
        return {"slug": "halden", "name": "Halden Capital",
                "edition": "advisor",
                "domains": ["halden.tendersense.gr"],
                "notes": "secret", "contact_email": "x@y.gr"}

    monkeypatch.setattr(tenancy, "resolve_org_by_host", fake)
    r = client.get("/api/public/org-context",
                   headers={"Host": "halden.tendersense.gr"})
    assert r.status_code == 200
    org = r.json()["org"]
    assert org == {"slug": "halden", "name": "Halden Capital",
                   "edition": "advisor"}
    assert "domains" not in org and "notes" not in org


def test_org_context_platform_host(monkeypatch, client):
    import backend.core.tenancy as tenancy

    async def none(host):
        return None

    monkeypatch.setattr(tenancy, "resolve_org_by_host", none)
    r = client.get("/api/public/org-context",
                   headers={"Host": "tendersense.gr"})
    assert r.status_code == 200
    assert r.json() == {"org": None}
