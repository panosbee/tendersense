"""Tests: bounded unified-graph viewport."""
from __future__ import annotations

import asyncio

from backend.core.graph.viewport import ego_viewport


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    async def to_list(self, limit):
        return self.rows[:limit]

    def limit(self, n):
        return self


class _Collection:
    def __init__(self, rows=None):
        self.rows = rows or []

    def find(self, *args, **kwargs):
        return _Cursor(self.rows)


class _DB:
    def __init__(self, edges):
        self.edges = _Collection(edges)

    def __getitem__(self, name):
        if name == "graph_edges":
            return self.edges
        return _Collection()


def _edge(edge_id, src, dst, status="observed"):
    return {
        "_id": edge_id,
        "src": src,
        "dst": dst,
        "relation": "RELATED",
        "status": status,
        "source_tier": "A",
        "domain": "test",
        "valid_to": None,
    }


def test_viewport_is_bounded_and_has_both_endpoints():
    db = _DB([
        _edge("e1", "company:1", "authority:x"),
        _edge("e2", "company:1", "company:2"),
    ])
    out = asyncio.run(ego_viewport(db, focus="company:1", depth=1, limit=60))
    ids = {node["id"] for node in out["nodes"]}
    assert ids == {"company:1", "authority:x", "company:2"}
    assert len(out["edges"]) == 2
    assert out["truncated"] is False


def test_viewport_caps_nodes_without_dangling_edges():
    db = _DB([
        _edge("e" + str(i), "company:1", "company:" + str(i))
        for i in range(1, 26)
    ])
    out = asyncio.run(ego_viewport(db, focus="company:1", depth=1, limit=20))
    assert len(out["nodes"]) == 20
    assert out["truncated"] is True
    node_ids = {node["id"] for node in out["nodes"]}
    for edge in out["edges"]:
        assert edge["src"] in node_ids
        assert edge["dst"] in node_ids
