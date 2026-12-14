"""Tests: company_lookup chat tool (ΓΕΜΗ) — handler, registry, authority."""
from __future__ import annotations

import asyncio

from bson import ObjectId

from backend.core.agent import tools as t
from backend.core.investsense import gemi

_UID = ObjectId("507f1f77bcf86cd799439011")


def test_lookup_by_afm(monkeypatch):
    async def fake(afm):
        return {"arGemi": "375501000", "afm": afm,
                "coNameEl": "SPACE HELLAS"}

    monkeypatch.setattr(gemi, "get_company_by_afm", fake)
    out = asyncio.run(t._t_company_lookup(user_id=_UID, afm="094149709"))
    assert out["found"] is True
    assert out["company"]["name"] == "SPACE HELLAS"


def test_lookup_not_found(monkeypatch):
    async def fake(afm):
        return None

    monkeypatch.setattr(gemi, "get_company_by_afm", fake)
    out = asyncio.run(t._t_company_lookup(user_id=_UID, afm="000000000"))
    assert out["found"] is False
    assert "ΑΦΜ" in out["note"]


def test_lookup_by_name(monkeypatch):
    async def fake_search(*, name=None, limit=10):
        return [{"arGemi": "1", "afm": "1", "coNameEl": "NOVA ICT"},
                {"arGemi": "2", "afm": "2", "coNameEl": "NOVA ENERGY"}]

    monkeypatch.setattr(gemi, "search_companies", fake_search)
    out = asyncio.run(t._t_company_lookup(user_id=_UID, name="νοβα"))
    assert out["found"] is True
    assert len(out["results"]) == 2


def test_lookup_no_criteria():
    out = asyncio.run(t._t_company_lookup(user_id=_UID))
    assert out["found"] is False
    out2 = asyncio.run(t._t_company_lookup(user_id=_UID, name="ab"))
    assert out2["found"] is False


def test_dispatch_tool_company_lookup(monkeypatch):
    async def fake(afm):
        return {"arGemi": "375501000", "afm": afm, "coNameEl": "SPACE HELLAS"}

    monkeypatch.setattr(gemi, "get_company_by_afm", fake)
    out = asyncio.run(t.dispatch_tool(
        _UID, "company_lookup", '{"afm": "094149709"}'))
    assert out["found"] is True


def test_company_lookup_in_authority_tools():
    assert "company_lookup" in t.AUTHORITY_TOOL_NAMES
    specs = t.get_tool_specs(is_authority=True)
    names = [s["function"]["name"] for s in specs]
    assert "company_lookup" in names
    # Και σε supplier mode:
    all_names = [s["function"]["name"] for s in t.get_tool_specs(False)]
    assert "company_lookup" in all_names
