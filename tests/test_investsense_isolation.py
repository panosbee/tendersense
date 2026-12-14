"""Isolation tests — org A ΔΕΝ βλέπει/αγγίζει τίποτα του org B (Phase 0).

In-memory fake Motor (χωρίς DB) — ελέγχει ότι ΚΑΘΕ query του service φιλτράρει
org_id. Επίσης unit tests για το require_investsense gate.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException

from backend.core.investsense import service


class _Cursor:
    def __init__(self, items):
        self._items = list(items)

    def sort(self, *a, **k):
        return self

    def limit(self, n):
        self._items = self._items[:n]
        return self

    def __aiter__(self):
        self._it = iter(self._items)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None


def _match(doc, query):
    for k, v in query.items():
        dv = doc.get(k)
        if isinstance(v, dict) and "$ne" in v:
            if dv == v["$ne"]:
                return False
        elif dv != v:
            return False
    return True


class _Coll:
    def __init__(self):
        self.docs = []

    async def insert_one(self, doc):
        doc.setdefault("_id", ObjectId())
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id=doc["_id"])

    async def find_one(self, query, *a, **k):
        for d in self.docs:
            if _match(d, query):
                return dict(d)
        return None

    def find(self, query=None, *a, **k):
        return _Cursor([dict(d) for d in self.docs if _match(d, query or {})])

    async def update_one(self, query, update, upsert=False):
        for d in self.docs:
            if _match(d, query):
                for op, fields in update.items():
                    if op == "$set":
                        d.update(fields)
                return SimpleNamespace(modified_count=1)
        if upsert:
            new = dict(query)
            new.update(update.get("$set", {}))
            new.setdefault("_id", ObjectId())
            self.docs.append(new)
            return SimpleNamespace(modified_count=0, upserted_id=new["_id"])
        return SimpleNamespace(modified_count=0)

    async def delete_one(self, query):
        for i, d in enumerate(self.docs):
            if _match(d, query):
                self.docs.pop(i)
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)


class _Db:
    def __init__(self):
        self._collections: dict[str, _Coll] = {}

    def __getitem__(self, name):
        return self._collections.setdefault(name, _Coll())


def _patch_db(monkeypatch) -> _Db:
    db = _Db()
    monkeypatch.setattr(service, "get_db", lambda: db)
    return db


ORG_A = ObjectId("aaaaaaaaaaaaaaaaaaaaaaaa")
ORG_B = ObjectId("bbbbbbbbbbbbbbbbbbbbbbbb")


def test_clients_fully_isolated(monkeypatch):
    _patch_db(monkeypatch)

    async def main():
        a = await service.create_client(ORG_A, name="Client A")
        await service.create_client(ORG_B, name="Client B")
        list_a = await service.list_clients(ORG_A)
        list_b = await service.list_clients(ORG_B)
        cross_get = await service.get_client(ORG_B, a["_id"])
        return list_a, list_b, cross_get

    list_a, list_b, cross_get = asyncio.run(main())
    assert [c["name"] for c in list_a] == ["Client A"]
    assert [c["name"] for c in list_b] == ["Client B"]
    assert cross_get is None


def test_update_and_archive_cross_org_denied(monkeypatch):
    _patch_db(monkeypatch)

    async def main():
        a = await service.create_client(ORG_A, name="Client A")
        upd = await service.update_client(ORG_B, a["_id"], name="hacked")
        arc = await service.archive_client(ORG_B, a["_id"])
        still = await service.get_client(ORG_A, a["_id"])
        return upd, arc, still

    upd, arc, still = asyncio.run(main())
    assert upd is False
    assert arc is False
    assert still["name"] == "Client A"  # άθικτο


def test_mandate_cannot_reference_foreign_client(monkeypatch):
    _patch_db(monkeypatch)

    async def main():
        client_b = await service.create_client(ORG_B, name="Client B")
        with pytest.raises(ValueError):
            await service.create_mandate(ORG_A, client_id=client_b["_id"],
                                         title="cross-org")

    asyncio.run(main())


def test_mandates_isolated(monkeypatch):
    _patch_db(monkeypatch)

    async def main():
        client_a = await service.create_client(ORG_A, name="Client A")
        m = await service.create_mandate(ORG_A, client_id=client_a["_id"],
                                         title="Mandate A")
        list_b = await service.list_mandates(ORG_B)
        get_b = await service.get_mandate(ORG_B, m["_id"])
        upd_b = await service.update_mandate(ORG_B, m["_id"], title="hacked")
        list_a = await service.list_mandates(ORG_A)
        return list_a, list_b, get_b, upd_b

    list_a, list_b, get_b, upd_b = asyncio.run(main())
    assert len(list_a) == 1
    assert list_b == []
    assert get_b is None
    assert upd_b is False


def test_archived_clients_hidden(monkeypatch):
    _patch_db(monkeypatch)

    async def main():
        c = await service.create_client(ORG_A, name="Old Client")
        await service.archive_client(ORG_A, c["_id"])
        hidden = await service.list_clients(ORG_A)
        shown = await service.list_clients(ORG_A, include_archived=True)
        return hidden, shown

    hidden, shown = asyncio.run(main())
    assert hidden == []
    assert len(shown) == 1


# ── require_investsense gate ───────────────────────────────────────────────
def _user(admin: bool = False):
    return SimpleNamespace(is_admin=admin, id=ObjectId())


def _org(edition: str = "advisor", status: str = "active"):
    return {"_id": ORG_A, "edition": edition, "status": status,
            "slug": "halden"}


def _call(user, org):
    from backend.deps import require_investsense

    return asyncio.run(require_investsense(user=user, org=org))


def test_gate_rejects_missing_org():
    with pytest.raises(HTTPException) as exc:
        _call(_user(), None)
    assert exc.value.status_code == 403


def test_gate_rejects_suspended():
    with pytest.raises(HTTPException):
        _call(_user(), _org(status="suspended"))


def test_gate_rejects_non_advisor_edition_for_member():
    with pytest.raises(HTTPException):
        _call(_user(), _org(edition="tender"))


def test_gate_rejects_non_member(monkeypatch):
    import backend.db.repositories.organization_repo as repo

    async def not_member(org_id, user_id):
        return False

    monkeypatch.setattr(repo, "is_member", not_member)
    with pytest.raises(HTTPException):
        _call(_user(), _org())


def test_gate_allows_member(monkeypatch):
    import backend.db.repositories.organization_repo as repo

    async def member(org_id, user_id):
        return True

    monkeypatch.setattr(repo, "is_member", member)
    ctx = _call(_user(), _org())
    assert ctx.org["slug"] == "halden"
    assert ctx.org_id == ORG_A


def test_gate_rejects_admin_without_membership():
    # Strict isolation: ΚΑΝΕΝΑ admin bypass χωρίς membership.
    with pytest.raises(HTTPException) as exc:
        _call(_user(admin=True), _org(edition="tender"))
    assert exc.value.status_code == 403


def test_gate_allows_admin_if_member(monkeypatch):
    import backend.db.repositories.organization_repo as repo

    async def member(org_id, user_id):
        return True

    monkeypatch.setattr(repo, "is_member", member)
    ctx = _call(_user(admin=True), _org())
    assert ctx.org_id == ORG_A
