"""Tests για FundSense pilot access (per-org flag) — χωρίς DB."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.deps import require_fundsense_beta


async def test_admin_passes() -> None:
    dep = require_fundsense_beta()
    user = SimpleNamespace(is_admin=True, fundsense_beta=False)
    assert await dep(user=user) is user


async def test_pilot_flag_passes() -> None:
    dep = require_fundsense_beta()
    user = SimpleNamespace(is_admin=False, fundsense_beta=True, plan="starter")
    assert await dep(user=user) is user


async def test_business_plan_passes() -> None:
    dep = require_fundsense_beta()
    user = SimpleNamespace(is_admin=False, fundsense_beta=False, plan="business")
    assert await dep(user=user) is user
    ent = SimpleNamespace(is_admin=False, fundsense_beta=False,
                          plan="enterprise")
    assert await dep(user=ent) is ent


async def test_pro_plan_gets_402() -> None:
    dep = require_fundsense_beta()
    user = SimpleNamespace(is_admin=False, fundsense_beta=False, plan="pro")
    with pytest.raises(HTTPException) as exc:
        await dep(user=user)
    assert exc.value.status_code == 402
    assert exc.value.detail["plan"] == "pro"


async def test_institution_segment_passes() -> None:
    dep = require_fundsense_beta()
    user = SimpleNamespace(is_admin=False, fundsense_beta=False,
                           plan="starter", segment="institution")
    assert await dep(user=user) is user


def test_account_type_validation() -> None:
    from pydantic import ValidationError

    from backend.models.user import UserCreate

    ok = UserCreate(email="inst@uni.gr", password="x" * 10,
                    company_name="Πανεπιστήμιο", account_type="institution")
    assert ok.account_type == "institution"
    with pytest.raises(ValidationError):
        UserCreate(email="x@y.gr", password="x" * 10, company_name="X",
                   account_type="invalid")


async def test_plain_user_gets_402() -> None:
    dep = require_fundsense_beta()
    user = SimpleNamespace(is_admin=False, fundsense_beta=False)
    with pytest.raises(HTTPException) as exc:
        await dep(user=user)
    assert exc.value.status_code == 402
    assert exc.value.detail["code"] == "upgrade_required"
    assert exc.value.detail["feature"] == "fundsense_bridge"


async def test_missing_flags_default_rejected() -> None:
    dep = require_fundsense_beta()
    with pytest.raises(HTTPException) as exc:
        await dep(user=SimpleNamespace())
    assert exc.value.status_code == 402
