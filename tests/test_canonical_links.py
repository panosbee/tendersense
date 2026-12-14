"""Canonical cross-module links — graph shape and unsupported kinds."""
from __future__ import annotations

import asyncio

from backend.core.links.canonical import _Graph, resolve_links


def test_graph_dedupes_nodes_and_edges() -> None:
    g = _Graph()
    a = g.node("Company", "111", "A")
    b = g.node("Tender", "t1", "T")
    g.edge(a, b, "company_participated", "tender_awards")
    g.edge(a, b, "company_participated", "tender_awards")
    payload = g.payload({"type": "Company", "id": "111"})
    assert payload["counts"] == {"nodes": 2, "edges": 1}
    assert payload["edges"][0]["source"] == "tender_awards"


def test_unknown_kind_returns_note() -> None:
    out = asyncio.run(resolve_links(None, "unknown", "x"))
    assert out["nodes"] == []
    assert "company" in out["note"]
