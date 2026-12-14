"""Tests: render_chart + invest tools (registry)."""
from __future__ import annotations

import asyncio

from bson import ObjectId

from backend.core.agent import tools as T


def test_render_chart_bar_spec() -> None:
    out = asyncio.run(T._t_render_chart(
        ObjectId(), kind="bar", title="X", labels=["a", "b"],
        series=[{"name": "S", "values": [1, 2]}]))
    assert out["render"] == "chart"
    assert out["kind"] == "bar"
    assert out["series"][0]["values"] == [1.0, 2.0]
    assert out["title"] == "X"


def test_render_chart_flow() -> None:
    out = asyncio.run(T._t_render_chart(
        ObjectId(), kind="flow", code="graph TD; A-->B"))
    assert out["render"] == "flow"
    assert "graph TD" in out["code"]


def test_render_chart_abstains_without_data() -> None:
    out = asyncio.run(T._t_render_chart(ObjectId(), kind="bar"))
    assert "error" in out


def test_render_chart_sanitizes_values() -> None:
    out = asyncio.run(T._t_render_chart(
        ObjectId(), kind="line", labels=["a"],
        series=[{"name": "S", "values": ["bad", 3]}]))
    assert out["series"][0]["values"] == [0.0, 3.0]


def test_invest_tools_registered() -> None:
    for name in ("render_chart", "invest_companies", "invest_surety",
                 "invest_company", "invest_client_intel", "invest_financials"):
        assert name in T._TOOL_REGISTRY, name
    specs = {s["function"]["name"] for s in T.TOOL_SPECS}
    for name in ("render_chart", "invest_companies", "invest_surety",
                 "invest_company", "invest_client_intel", "invest_financials"):
        assert name in specs, name
