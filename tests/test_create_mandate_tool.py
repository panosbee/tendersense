"""Tests: create_mandate tool — interview flow, fuzzy client, preview/confirm."""
from __future__ import annotations

import asyncio

from bson import ObjectId

from backend.core.agent import tools as T


def test_split_field_str_and_list() -> None:
    assert T._split_field("data center, ΑΠΕ , data center") == [
        "data center", "ΑΠΕ"]
    assert T._split_field(["a", " b ", "a"]) == ["a", "b"]
    assert T._split_field(None) == []


def test_match_client_exact_and_contains() -> None:
    clients = [{"name": "Demo Εταιρεία Υποδομών ΑΕ", "_id": 1}]
    assert T._match_client(clients, "demo εταιρεία υποδομών αε")["_id"] == 1
    assert T._match_client(clients, "Εταιρεία Υποδομών")["_id"] == 1
    assert T._match_client(clients, "Άγνωστη") is None
    assert T._match_client(clients, "") is None


def test_match_client_greek_accents() -> None:
    clients = [{"name": "Νόβα Τράπεζα", "_id": 2}]
    assert T._match_client(clients, "Νοβα Τραπεζα")["_id"] == 2


class _Svc:
    def __init__(self, clients=None):
        self.clients = clients or []
        self.created_clients: list[str] = []
        self.created_mandates: list[dict] = []

    async def list_clients(self, org_id):
        return self.clients

    async def create_client(self, org_id, *, name, **kw):
        doc = {"_id": ObjectId(), "name": name}
        self.clients.append(doc)
        self.created_clients.append(name)
        return doc

    async def create_mandate(self, org_id, *, client_id, title, **kw):
        doc = {"_id": ObjectId(), "title": title,
               "client_id": client_id, **kw}
        self.created_mandates.append(doc)
        return doc


def _patch(monkeypatch, orgs, svc):
    import backend.core.investsense.service as service
    import backend.db.repositories.organization_repo as repo

    async def fake_orgs(user_id):
        return orgs

    monkeypatch.setattr(repo, "list_orgs_for_user", fake_orgs)
    monkeypatch.setattr(service, "list_clients", svc.list_clients)
    monkeypatch.setattr(service, "create_client", svc.create_client)
    monkeypatch.setattr(service, "create_mandate", svc.create_mandate)


_ORG = {"_id": ObjectId(), "slug": "halden", "name": "Halden",
        "edition": "advisor", "status": "active"}


def test_no_org(monkeypatch) -> None:
    _patch(monkeypatch, [], _Svc())
    out = asyncio.run(T._t_create_mandate(ObjectId(), title="X",
                                          client_name="Y"))
    assert out["ok"] is False
    assert "org" in out["note"].lower() or "οργανισ" in out["note"]


def test_missing_fields(monkeypatch) -> None:
    _patch(monkeypatch, [_ORG], _Svc())
    out = asyncio.run(T._t_create_mandate(ObjectId()))
    assert out["ok"] is False
    assert any("title" in n for n in out["need"])
    assert any("client_name" in n for n in out["need"])


def test_multi_org_requires_slug(monkeypatch) -> None:
    org2 = {**_ORG, "slug": "other"}
    _patch(monkeypatch, [_ORG, org2], _Svc())
    out = asyncio.run(T._t_create_mandate(ObjectId(), title="X",
                                          client_name="Y"))
    assert out["ok"] is False
    assert set(out["orgs"]) == {"halden", "other"}


def test_preview_existing_client_does_not_create(monkeypatch) -> None:
    svc = _Svc([{"_id": ObjectId(), "name": "Demo Εταιρεία Υποδομών ΑΕ"}])
    _patch(monkeypatch, [_ORG], svc)
    out = asyncio.run(T._t_create_mandate(
        ObjectId(), title="Data centers", client_name="Demo Εταιρεία Υποδομών",
        sectors="data center, ΑΠΕ", ticket_min_eur=50e6,
        ticket_max_eur=150e6))
    assert out["ok"] is True and out["created"] is False
    p = out["preview"]
    assert p["new_client"] is False
    assert p["client"] == "Demo Εταιρεία Υποδομών ΑΕ"
    assert p["sectors"] == ["data center", "ΑΠΕ"]
    assert svc.created_mandates == []


def test_confirm_creates_mandate_and_new_client(monkeypatch) -> None:
    svc = _Svc()
    _patch(monkeypatch, [_ORG], svc)
    out = asyncio.run(T._t_create_mandate(
        ObjectId(), title="Υγεία ΕΣΥ", client_name="Νέα Εταιρεία",
        sectors="υγεία", ticket_min_eur=10e6, confirm=True))
    assert out["ok"] is True and out["created"] is True
    assert out["new_client"] is True
    assert svc.created_clients == ["Νέα Εταιρεία"]
    assert len(svc.created_mandates) == 1
    assert svc.created_mandates[0]["title"] == "Υγεία ΕΣΥ"


def test_confirm_uses_existing_client(monkeypatch) -> None:
    cid = ObjectId()
    svc = _Svc([{"_id": cid, "name": "Nova"}])
    _patch(monkeypatch, [_ORG], svc)
    out = asyncio.run(T._t_create_mandate(
        ObjectId(), title="X", client_name="Nova", confirm=True))
    assert out["ok"] is True
    assert svc.created_clients == []
    assert svc.created_mandates[0]["client_id"] == cid
