"""Tenants & RBAC — Φάση Α, Ε5.

Tenants: supplier, public_authority, admin (ο admin βλέπει τα πάντα —
είναι ο διαχειριστής της πλατφόρμας, ΟΧΙ πελάτης).
Απομόνωση: ο supplier ΔΕΝ βλέπει authority KB/δεδομένα και αντίστροφα —
σε επίπεδο API, με guard πριν το handler.

RBAC (μέσα σε tenant): owner | bid_manager | reviewer | observer.
Προετοιμάζει το Bid Room — ο owner διοικεί, οι υπόλοιποι συνεργάζονται
με περιορισμένα δικαιώματα.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

TENANT_SUPPLIER = "supplier"
TENANT_AUTHORITY = "public_authority"
TENANT_ADMIN = "admin"

MEMBER_ROLES = ("owner", "bid_manager", "reviewer", "observer")


class TenantError(ValueError):
    pass


def tenant_of(user: Any) -> str:
    if getattr(user, "is_admin", False):
        return TENANT_ADMIN
    role = getattr(user, "role", None) or TENANT_SUPPLIER
    if role == TENANT_AUTHORITY:
        return TENANT_AUTHORITY
    return TENANT_SUPPLIER


# Permission matrix — τι επιτρέπεται ανά tenant. Ο admin: ΟΛΑ.
PERMISSIONS: dict[str, dict[str, bool]] = {
    TENANT_SUPPLIER: {
        "kb:read": True,
        "kb:write": True,
        "matches:read": True,
        "opportunities:read": True,
        "drafts:read": True,
        "drafts:write": True,
        "authority:read": False,  # ΟΧΙ η εσωτερική όψη φορέα
        "actions:approve": True,
    },
    TENANT_AUTHORITY: {
        "kb:read": False,   # ΟΧΙ το KB προμηθευτών
        "kb:write": False,
        "matches:read": False,
        "opportunities:read": False,
        "drafts:read": False,
        "drafts:write": False,
        "authority:read": True,
        "actions:approve": True,
    },
    TENANT_ADMIN: {k: True for k in (
        "kb:read", "kb:write", "matches:read", "opportunities:read",
        "drafts:read", "drafts:write", "authority:read", "actions:approve")},
}

# Ενέργειες που ΜΟΝΟ ο owner (ή admin) εκτελεί.
OWNER_ONLY = {"kb:write", "drafts:write"}


@dataclass(frozen=True)
class AccessDecision:
    allowed: bool
    reason: str = ""


def can(user: Any, permission: str) -> AccessDecision:
    tenant = tenant_of(user)
    matrix = PERMISSIONS.get(tenant, {})
    if not matrix.get(permission):
        return AccessDecision(False, f"tenant={tenant}: {permission} δεν επιτρέπεται")
    tenant_role = getattr(user, "tenant_role", None) or "owner"
    if permission in OWNER_ONLY and tenant_role not in ("owner",) and tenant != TENANT_ADMIN:
        return AccessDecision(False, f"{permission} απαιτεί owner (τώρα: {tenant_role})")
    return AccessDecision(True)


def assert_can(user: Any, permission: str) -> None:
    decision = can(user, permission)
    if not decision.allowed:
        raise TenantError(decision.reason)


def assert_same_tenant(user: Any, resource_owner_user_id: Any) -> None:
    """Απομόνωση δεδομένων: ο χρήστης βλέπει ΜΟΝΟ δικά του resources —
    εκτός αν είναι admin."""
    if tenant_of(user) == TENANT_ADMIN:
        return
    if str(getattr(user, "id", "")) != str(resource_owner_user_id):
        raise TenantError("Το resource ανήκει σε άλλον tenant/χρήστη")


def assert_no_cross_kb(user: Any) -> None:
    """Ο φορέας δεν βλέπει ποτέ το Knowledge Base των προμηθευτών."""
    assert_can(user, "kb:read")


def assert_supplier(user: Any) -> None:
    """Το endpoint αφορά ΜΟΝΟ προμηθευτές (και admin)."""
    if tenant_of(user) == TENANT_AUTHORITY:
        raise TenantError("Το endpoint αφορά λογαριασμούς προμηθευτή.")


BID_ROLE_ACTIONS = {
    "owner": {"edit", "review", "approve", "export"},
    "bid_manager": {"edit", "review", "approve", "export"},
    "reviewer": {"review"},
    "observer": set(),
}


def has_bid_permission(user: Any, action: str) -> bool:
    if getattr(user, "is_admin", False):
        return True
    role = getattr(user, "tenant_role", None) or "owner"
    return action in BID_ROLE_ACTIONS.get(role, set())


def assert_bid_permission(user: Any, action: str) -> None:
    if not has_bid_permission(user, action):
        raise TenantError(f"Bid action '{action}' ??? ??????????? ??? role={getattr(user, 'tenant_role', 'owner')}")


_ORG_ROLE_MAP = {
    "owner": "owner",
    "bid": "bid_manager",
    "technical": "reviewer",
    "commercial": "reviewer",
    "analyst": "reviewer",
    "executive": "observer",
    "viewer": "observer",
}


async def bid_role_for_org(user: Any, org: dict[str, Any] | None,
                           db: Any | None = None) -> str:
    if not org or org.get("_id") is None:
        return getattr(user, "tenant_role", None) or "owner"
    if db is None:
        from backend.db.mongo import get_db
        db = get_db()
    try:
        row = await db["org_members"].find_one(
            {"org_id": org["_id"], "user_id": user.id}, {"role": 1})
    except Exception:  # noqa: BLE001
        return "observer"
    return _ORG_ROLE_MAP.get(str((row or {}).get("role") or "viewer"), "observer")


async def has_bid_permission_for_org(user: Any, org: dict[str, Any] | None,
                                     action: str, db: Any | None = None) -> bool:
    if getattr(user, "is_admin", False):
        return True
    role = await bid_role_for_org(user, org, db=db)
    return action in BID_ROLE_ACTIONS.get(role, set())


async def assert_bid_permission_for_org(user: Any, org: dict[str, Any] | None,
                                        action: str, db: Any | None = None) -> None:
    if not await has_bid_permission_for_org(user, org, action, db=db):
        raise TenantError(f"Bid action '{action}' ??? ??????????? ??? ????? ??? org ????")
