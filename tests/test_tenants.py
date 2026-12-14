"""Tests — Tenants & RBAC (Φάση Α, Ε5) — pure guards, χωρίς DB."""
import pytest

from backend.core.agent.tenants import (
    TENANT_ADMIN,
    TENANT_AUTHORITY,
    TENANT_SUPPLIER,
    TenantError,
    assert_can,
    assert_no_cross_kb,
    assert_same_tenant,
    assert_supplier,
    can,
    tenant_of,
)


class _U:
    def __init__(self, role="supplier", tenant_role="owner", is_admin=False, uid="u1"):
        self.role = role
        self.tenant_role = tenant_role
        self.is_admin = is_admin
        self.id = uid


def test_tenant_of_mapping():
    assert tenant_of(_U(role="supplier")) == TENANT_SUPPLIER
    assert tenant_of(_U(role="public_authority")) == TENANT_AUTHORITY
    assert tenant_of(_U(is_admin=True)) == TENANT_ADMIN
    assert tenant_of(_U(role=None)) == TENANT_SUPPLIER  # παλιοί λογαριασμοί


def test_cross_kb_isolation():
    authority = _U(role="public_authority")
    assert can(authority, "kb:read").allowed is False
    with pytest.raises(TenantError):
        assert_no_cross_kb(authority)
    supplier = _U(role="supplier")
    assert can(supplier, "kb:read").allowed is True


def test_authority_view_isolation():
    supplier = _U(role="supplier")
    assert can(supplier, "authority:read").allowed is False
    authority = _U(role="public_authority")
    assert can(authority, "authority:read").allowed is True


def test_owner_only_actions():
    reviewer = _U(role="supplier", tenant_role="reviewer")
    assert can(reviewer, "kb:read").allowed is True
    assert can(reviewer, "kb:write").allowed is False  # owner-only
    owner = _U(role="supplier", tenant_role="owner")
    assert can(owner, "kb:write").allowed is True
    admin = _U(is_admin=True)
    assert can(admin, "kb:write").allowed is True


def test_same_tenant_resource_guard():
    u1 = _U(uid="a")
    with pytest.raises(TenantError):
        assert_same_tenant(u1, "b")
    assert_same_tenant(u1, "a")
    assert_same_tenant(_U(is_admin=True, uid="admin"), "οτιδήποτε")


def test_supplier_only_endpoint_guard():
    authority = _U(role="public_authority")
    with pytest.raises(TenantError):
        assert_supplier(authority)
    assert_supplier(_U(role="supplier"))
    assert_supplier(_U(is_admin=True))
