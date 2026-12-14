"""Tests για VAT flow, usage limits και job shields (production hardening)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.core import usage
from backend.core.company_bi import outcomes as outcomes_mod
from backend.core.company_bi import vat_flow


async def _aiter(docs):
    for d in docs:
        yield d


class _Cur:
    def __init__(self, docs):
        self._docs = docs

    def __aiter__(self):
        return _aiter(self._docs)


def test_normalize_vat() -> None:
    assert vat_flow.normalize_vat(" 099 356 797 ") == "099356797"
    assert vat_flow.normalize_vat("EL099356797") == "099356797"
    assert vat_flow.normalize_vat(None) is None
    assert vat_flow.normalize_vat("abc") is None


def test_is_valid_greek_vat() -> None:
    assert vat_flow.is_valid_greek_vat("099356797") is True
    assert vat_flow.is_valid_greek_vat("130350420") is True
    assert vat_flow.is_valid_greek_vat("123456789") is False
    assert vat_flow.is_valid_greek_vat("12345") is False
    assert vat_flow.is_valid_greek_vat(None) is False


class _OneColl:
    def __init__(self, doc=None):
        self.doc = doc

    async def find_one(self, flt, projection=None):  # noqa: ANN001
        return self.doc


@pytest.mark.asyncio
async def test_resolve_user_vat_prefers_user_then_profile() -> None:
    db = {"supplier_profile": _OneColl({"vat_number": "099356797"})}
    assert await vat_flow.resolve_user_vat(
        db, SimpleNamespace(id="u1", vat_number=None)) == "099356797"
    assert await vat_flow.resolve_user_vat(
        db, SimpleNamespace(id="u1", vat_number="130350420")) == "130350420"


class _UColl:
    def __init__(self, docs):
        self.docs = docs

    def find(self, flt):
        return _Cur(self.docs)


@pytest.mark.asyncio
async def test_ensure_within_limit(monkeypatch) -> None:
    user = SimpleNamespace(id="u1", is_admin=False, plan="starter", role="supplier")
    ok_db = {"usage_counters": _UColl(
        [{"kind": "ai_actions", "count": 5, "month": usage.current_month()}])}
    monkeypatch.setattr(usage, "get_db", lambda: ok_db)
    await usage.ensure_within_limit(user, "ai_actions", "ai_actions_month")

    over_db = {"usage_counters": _UColl(
        [{"kind": "ai_actions", "count": 100, "month": usage.current_month()}])}
    monkeypatch.setattr(usage, "get_db", lambda: over_db)
    with pytest.raises(HTTPException) as exc:
        await usage.ensure_within_limit(user, "ai_actions", "ai_actions_month")
    assert exc.value.status_code == 402
    assert exc.value.detail["code"] == "upgrade_required"


@pytest.mark.asyncio
async def test_ensure_within_limit_unlimited_for_enterprise(monkeypatch) -> None:
    user = SimpleNamespace(id="u1", is_admin=False, plan="enterprise", role="supplier")
    over_db = {"usage_counters": _UColl(
        [{"kind": "ai_actions", "count": 10**6, "month": usage.current_month()}])}
    monkeypatch.setattr(usage, "get_db", lambda: over_db)
    await usage.ensure_within_limit(user, "ai_actions", "ai_actions_month")


class _UsersColl:
    def find(self, flt, projection=None):  # noqa: ANN001
        return _Cur([{"_id": "u1", "vat_number": "111"}, {"_id": "u2", "vat_number": "222"}])


@pytest.mark.asyncio
async def test_close_outcomes_all_shields_per_user_failures(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_close(db, user, *, apply=True):  # noqa: ANN001
        calls.append(str(user["_id"]))
        if user["_id"] == "u1":
            raise RuntimeError("boom")
        return {"scanned": 1, "won": 1, "awarded_elsewhere": 0, "skipped_no_vat": 0}

    monkeypatch.setattr(outcomes_mod, "close_outcomes_for_user", fake_close)
    db = {"users": _UsersColl()}
    total = await outcomes_mod.close_outcomes_all(db, apply=True)
    assert calls == ["u1", "u2"]
    assert total["users"] == 1
    assert total["won"] == 1
