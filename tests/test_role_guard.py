"""Tests: server-side role guards (role_has_section + require_section).

Θεμελιώδης αρχή: OFF-BY-DEFAULT — χωρίς ρόλο ΟΛΑ ελεύθερα (μηδέν επίπτωση
στους υπάρχοντες χρήστες!). Ο guard ενεργοποιείται μόνο όταν αποδοθεί ρόλος.
"""
from __future__ import annotations

import asyncio

import pytest

from backend.core.investsense.roles import role_has_section


def test_role_has_section_off_by_default() -> None:
    assert role_has_section(None, "Intelligence") is True
    assert role_has_section("", "Intelligence") is True
    assert role_has_section("unknown_future_role", "Intelligence") is True


def test_role_has_section_matrix() -> None:
    assert role_has_section("technical", "Intelligence") is True
    assert role_has_section("technical", "Company Knowledge") is True
    assert role_has_section("technical", "Σήμερα") is False
    assert role_has_section("bid", "Workspaces") is True
    assert role_has_section("bid", "Intelligence") is False
    assert role_has_section("executive", "Χρηματοδότηση") is True
    assert role_has_section("executive", "Workspaces") is False
    assert role_has_section("commercial", "Workspaces") is False
    # Analyst = πλήρη δεδομένα — ΟΛΑ (sections=None).
    assert role_has_section("analyst", "Workspaces") is True
    assert role_has_section("analyst", "Οτιδήποτε") is True


def test_require_section_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import deps
    from fastapi import HTTPException

    calls = {"role": "technical"}

    async def fake_role(uid, org_id=None):  # noqa: ANN001
        return calls["role"]

    monkeypatch.setattr(
        "backend.db.repositories.organization_repo.role_for_user", fake_role)

    class _U:
        id = "000000000000000000000000"
        is_admin = False

    class _A:
        id = "000000000000000000000000"
        is_admin = True

    # technical → Intelligence ✓
    asyncio.run(deps.require_section("Intelligence")(user=_U()))
    # technical → Workspaces ✗ (403)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(deps.require_section("Workspaces")(user=_U()))
    assert exc.value.status_code == 403
    # ΚΑΝΕΝΑ admin bypass: ο admin υπόκειται στον ίδιο role guard.
    with pytest.raises(HTTPException) as exc_admin:
        asyncio.run(deps.require_section("Workspaces")(user=_A()))
    assert exc_admin.value.status_code == 403
    # χωρίς ρόλο → όλα
    calls["role"] = None
    asyncio.run(deps.require_section("Workspaces")(user=_U()))
    # bid → Workspaces ✓, Intelligence ✗
    calls["role"] = "bid"
    asyncio.run(deps.require_section("Workspaces")(user=_U()))
    with pytest.raises(HTTPException) as exc2:
        asyncio.run(deps.require_section("Intelligence")(user=_U()))
    assert exc2.value.status_code == 403
