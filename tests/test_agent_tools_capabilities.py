"""Tests για τα νέα agent tools (Φ2) — registry + handlers με fakes."""
from __future__ import annotations

import asyncio

import backend.core.agent.tools as tools
from backend.core.agent.tools import TOOL_SPECS, _TOOL_REGISTRY

NEW_TOOLS = ("my_capabilities", "list_service_matches", "partner_suggestions")


def _spec_names() -> set[str]:
    return {s["function"]["name"] for s in TOOL_SPECS}


def test_new_capability_tools_registered():
    names = _spec_names()
    for name in NEW_TOOLS:
        assert name in names, f"{name} missing from TOOL_SPECS"
        assert name in _TOOL_REGISTRY, f"{name} missing from registry"
    # Δεν εκτίθενται σε Authority Mode
    for name in NEW_TOOLS:
        assert name not in tools.AUTHORITY_TOOL_NAMES


def test_my_capabilities_handler(monkeypatch):
    import backend.api.capabilities as cap_api

    async def fake_get(user):
        return {
            "services": [{"title": "Υπηρεσίες IT", "cpv_codes": ["72000000"]}],
            "certifications": [{"name": "ISO 27001"}],
            "references": [],
            "partners": [],
        }

    monkeypatch.setattr(cap_api, "get_capabilities", fake_get)
    out = asyncio.run(tools._t_my_capabilities(user_id="u1"))
    assert out["counts"]["services"] == 1
    assert out["counts"]["certifications"] == 1
    assert out["certifications"][0]["name"] == "ISO 27001"


def test_list_service_matches_handler(monkeypatch):
    async def fake_list(user_id, **kwargs):
        assert kwargs.get("product_kind") == "service"
        return ([{
            "_id": "m1", "tender_id": "t1", "product_name": "Υπηρεσίες IT",
            "product_sku": "SVC-1", "tender_title": "Διαγωνισμός",
            "tender_authority_name": "Δήμος", "tender_region": "Κρήτη",
            "tender_estimated_value_eur": 1000.0, "tender_deadline": None,
            "score": 0.9, "user_status": "new",
        }], 1)

    monkeypatch.setattr(tools.match_repo, "list_for_user", fake_list)
    out = asyncio.run(tools._t_list_service_matches(user_id="u1"))
    assert out["total"] == 1
    assert out["items"][0]["service"] == "Υπηρεσίες IT"
    assert out["items"][0]["region"] == "Κρήτη"


def test_partner_suggestions_handler(monkeypatch):
    import backend.api.capabilities as cap_api

    async def fake_suggest(cpv=None, user=None):
        return {"items": [{"name": "ALPHA IT", "vat": "111"}], "cpv_prefixes": ["720000"]}

    monkeypatch.setattr(cap_api, "partner_suggestions", fake_suggest)
    out = asyncio.run(tools._t_partner_suggestions(user_id="u1", cpv="72000000"))
    assert out["items"][0]["name"] == "ALPHA IT"


def test_unified_graph_tool_registered_and_documented():
    names = _spec_names()
    assert "unified_graph" in names
    assert "unified_graph" in _TOOL_REGISTRY
    from backend.core.agent.service import KALCHAS_KNOWLEDGE_ADDENDUM
    assert "UNIFIED CROSS-GRAPH" in KALCHAS_KNOWLEDGE_ADDENDUM
    assert "graph-link-20261028T172645Z" in KALCHAS_KNOWLEDGE_ADDENDUM
    assert "production_ready=false" in KALCHAS_KNOWLEDGE_ADDENDUM
    assert "holy grail" in KALCHAS_KNOWLEDGE_ADDENDUM.lower()


def test_unified_graph_quality_handler(monkeypatch):
    async def fake_org(host, user_id):
        return {"_id": "org1"}

    async def fake_quality(db, org_id=None):
        return {"total": 10, "org_id": org_id, "org_scoped": 2}

    monkeypatch.setattr("backend.core.tenancy.resolve_org_for_user", fake_org)
    monkeypatch.setattr("backend.core.graph.builder.graph_quality", fake_quality)
    monkeypatch.setattr("backend.db.mongo.get_db", lambda: object())
    out = asyncio.run(tools._t_unified_graph(user_id="u1", operation="quality"))
    assert out["total"] == 10
    assert out["org_id"] == "org1"


def test_my_plan_enterprise_negotiated_label(monkeypatch):
    from types import SimpleNamespace

    import backend.core.usage as usage

    class FakeUsers:
        async def find_one(self, *a, **k):
            return {"_id": "u1", "plan": "enterprise", "is_admin": False}

    monkeypatch.setattr(
        tools, "get_db", lambda: SimpleNamespace(users=FakeUsers()))

    async def fake_month(user_id):
        return {"ai_actions": 38}

    monkeypatch.setattr(usage, "get_month", fake_month)
    out = asyncio.run(tools._t_my_plan(user_id="u1"))
    assert out["plan"] == "enterprise"
    assert out["price_eur_month"] is None
    assert out["price_label"] == "Κατόπιν συνεννόησης"
