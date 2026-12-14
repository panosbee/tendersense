from __future__ import annotations

import asyncio
import pytest

from backend.core.agent.tenants import TenantError, assert_bid_permission, has_bid_permission


class U:
    def __init__(self, role):
        self.tenant_role = role
        self.is_admin = False


def test_owner_can_review_approve_export():
    user = U("owner")
    assert has_bid_permission(user, "review")
    assert has_bid_permission(user, "approve")
    assert has_bid_permission(user, "export")


def test_reviewer_can_review_but_not_export():
    user = U("reviewer")
    assert has_bid_permission(user, "review")
    assert not has_bid_permission(user, "approve")
    assert not has_bid_permission(user, "export")
    with pytest.raises(TenantError):
        assert_bid_permission(user, "export")


def test_observer_cannot_review():
    assert not has_bid_permission(U("observer"), "review")


class RoleDB:
    def __init__(self, role):
        self.role = role
        self.org_members = self

    def __getitem__(self, name):
        return self

    async def find_one(self, query, projection=None):
        return {"role": self.role}


class OrgUser:
    def __init__(self):
        self.id = "u1"
        self.is_admin = False


def test_org_role_mapping():
    from backend.core.agent.tenants import bid_role_for_org
    org = {"_id": "org1"}
    assert asyncio.run(bid_role_for_org(OrgUser(), org, db=RoleDB("owner"))) == "owner"
    assert asyncio.run(bid_role_for_org(OrgUser(), org, db=RoleDB("bid"))) == "bid_manager"
    assert asyncio.run(bid_role_for_org(OrgUser(), org, db=RoleDB("viewer"))) == "observer"
