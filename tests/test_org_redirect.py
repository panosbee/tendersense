"""Tests: advisor org host-aware redirect (auth/me organization + repo)."""
from __future__ import annotations

import asyncio

from bson import ObjectId

from backend.db.repositories import organization_repo as repo


class _Cursor:
    def __init__(self, items):
        self._it = iter(items)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None


class _MembersColl:
    def __init__(self, members):
        self.members = members

    def find(self, query):
        return _Cursor([m for m in self.members
                        if m.get("user_id") == query.get("user_id")])


class _OrgsColl:
    def __init__(self, orgs):
        self.orgs = orgs

    def find_one(self, query):
        async def _one():
            for o in self.orgs:
                if o["_id"] == query.get("_id"):
                    return o
            return None

        return _one()


class _Db:
    def __init__(self, members, orgs):
        self._members = _MembersColl(members)
        self._orgs = _OrgsColl(orgs)

    def __getitem__(self, name):
        if name == repo.COLLECTION_MEMBERS:
            return self._members
        return self._orgs


def test_list_orgs_for_user_filters_inactive(monkeypatch):
    uid = ObjectId()
    org_id, inactive_id = ObjectId(), ObjectId()
    db = _Db(
        members=[{"org_id": org_id, "user_id": uid},
                 {"org_id": inactive_id, "user_id": uid}],
        orgs=[
            {"_id": org_id, "slug": "halden", "name": "Halden Capital",
             "edition": "advisor", "status": "active",
             "domains": ["halden.tendersense.gr"]},
            {"_id": inactive_id, "slug": "x", "name": "X",
             "edition": "tender", "status": "suspended", "domains": []},
        ],
    )
    monkeypatch.setattr(repo, "get_db", lambda: db)
    orgs = asyncio.run(repo.list_orgs_for_user(uid))
    assert [o["slug"] for o in orgs] == ["halden"]


def test_list_orgs_for_user_no_memberships(monkeypatch):
    db = _Db(members=[], orgs=[])
    monkeypatch.setattr(repo, "get_db", lambda: db)
    assert asyncio.run(repo.list_orgs_for_user(ObjectId())) == []


def test_user_public_organization_field():
    from backend.models.user import UserOrgBrief, UserPublic

    me = UserPublic(
        id="1", email="a@b.gr", company_name="X",
        organization=UserOrgBrief(slug="halden", name="Halden Capital",
                                  edition="advisor",
                                  domain="halden.tendersense.gr"))
    dumped = me.model_dump()
    assert dumped["organization"]["domain"] == "halden.tendersense.gr"
    assert dumped["organization"]["edition"] == "advisor"

    plain = UserPublic(id="2", email="c@d.gr", company_name="Y")
    assert plain.model_dump()["organization"] is None
