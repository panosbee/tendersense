"""Tests: deterministic Labyrinth route alternatives."""
from __future__ import annotations

import asyncio

from backend.core.graph.routes import find_routes


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    async def to_list(self, limit):
        return self.rows[:limit]

    def limit(self, n):
        return self


class _Coll:
    def __init__(self, rows):
        self.rows = rows

    def find(self, query, *args, **kwargs):
        return _Cursor(self.rows)


class _DB:
    def __init__(self, rows):
        self.rows = rows

    def __getitem__(self, name):
        return _Coll(self.rows if name == "graph_edges" else [])


def _edge(src, dst, status="observed"):
    return {
        "_id": src + ">" + dst,
        "src": src,
        "dst": dst,
        "relation": "LINK",
        "status": status,
        "source_tier": "A",
        "valid_to": None,
    }


def test_routes_returns_multiple_verified_paths():
    db = _DB([
        _edge("company:1", "company:2"),
        _edge("company:2", "authority:x"),
        _edge("company:1", "company:3"),
        _edge("company:3", "authority:x"),
    ])
    out = asyncio.run(find_routes(
        db, src="company:1", dst="authority:x", max_hops=2, limit=5))
    assert out["found"] is True
    assert len(out["paths"]) == 2
    assert all(path["kind"] == "verified" for path in out["paths"])
    assert all(path["hops"] == 2 for path in out["paths"])


def test_routes_marks_hypothesis_paths():
    db = _DB([
        _edge("company:1", "company:2", status="hypothesis"),
        _edge("company:2", "authority:x", status="observed"),
    ])
    out = asyncio.run(find_routes(
        db, src="company:1", dst="authority:x", max_hops=2))
    assert out["paths"][0]["kind"] == "speculative"
    assert out["paths"][0]["hypothesis_edges"] == 1


def test_routes_reports_dead_end_and_unlock():
    db = _DB([_edge("company:1", "company:2")])
    out = asyncio.run(find_routes(
        db, src="company:1", dst="authority:missing", max_hops=2))
    assert out["found"] is False
    assert out["dead_ends"][0]["reason"] in (
        "no_path_within_limit", "no_outgoing_edges")
    assert out["unlock_actions"]


def test_verified_route_has_no_unlock_noise():
    db = _DB([
        _edge("company:1", "authority:x"),
    ])
    out = asyncio.run(find_routes(
        db, src="company:1", dst="authority:x", max_hops=1))
    assert out["paths"][0]["kind"] == "verified"
    assert out["unlock_actions"] == []
