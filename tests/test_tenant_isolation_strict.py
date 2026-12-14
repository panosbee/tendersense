"""Strict tenant isolation — no admin bypass, no as_user, no host-org leak."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException


def _user(*, admin: bool = False, role: str = "supplier"):
    return SimpleNamespace(
        id=ObjectId(), is_admin=admin, role=role, active=True,
        license_status="active", license_expires_at=None,
    )


def test_fundsense_as_user_disabled() -> None:
    from backend.api import fundsense

    with pytest.raises(HTTPException) as exc:
        asyncio.run(fundsense._target_user_id(_user(admin=True), "x@y.gr"))
    assert exc.value.status_code == 403


def test_require_org_admin_without_membership(monkeypatch) -> None:
    from backend import deps

    async def not_member(org_id, user_id):
        return False

    monkeypatch.setattr(
        "backend.db.repositories.organization_repo.is_member", not_member)
    org = {"_id": ObjectId(), "status": "active"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(deps.require_org(user=_user(admin=True), org=org))
    assert exc.value.status_code == 403


def test_require_org_admin_if_member(monkeypatch) -> None:
    from backend import deps

    async def member(org_id, user_id):
        return True

    monkeypatch.setattr(
        "backend.db.repositories.organization_repo.is_member", member)
    org = {"_id": ObjectId(), "status": "active"}
    ctx = asyncio.run(deps.require_org(user=_user(admin=True), org=org))
    assert ctx.org_id == org["_id"]


def test_require_authority_rejects_admin() -> None:
    from backend import deps

    with pytest.raises(HTTPException) as exc:
        asyncio.run(deps.require_authority(user=_user(admin=True)))
    assert exc.value.status_code == 403


def test_require_authority_allows_public_authority() -> None:
    from backend import deps

    u = _user(role="public_authority")
    assert asyncio.run(deps.require_authority(user=u)) is u
