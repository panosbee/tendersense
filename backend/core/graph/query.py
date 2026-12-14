"""Read helpers for the unified graph edge ledger."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from backend.core.graph.schema import EDGE_COLLECTION


def _dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip().replace("Z", "+00:00")
    for candidate in (text, text[:19], text[:10]):
        try:
            dt = datetime.fromisoformat(candidate)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def tenant_filter(org_id: Any = None) -> dict[str, Any]:
    if org_id is None:
        return {"tenant_scope": "public"}
    return {"$or": [
        {"tenant_scope": "public"},
        {"org_id": org_id},
    ]}


def current_filter(*, as_of: Any = None, org_id: Any = None) -> dict[str, Any]:
    base = tenant_filter(org_id)
    dt = _dt(as_of)
    if dt is None:
        return {"$and": [base, {"valid_to": None},
                         {"status": {"$ne": "superseded"}}]}
    return {"$and": [
        base,
        {"observed_at": {"$lte": dt}},
        {"$or": [{"valid_from": None}, {"valid_from": {"$lte": dt}}]},
        {"$or": [{"valid_to": None}, {"valid_to": {"$gt": dt}}]},
    ]}


def serialize(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, dict):
        return {k: serialize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [serialize(v) for v in value]
    return value


def serialize_edge(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: serialize(v) for k, v in doc.items() if k != "_id"}
    out["id"] = str(doc.get("_id")) if doc.get("_id") is not None else out.get("edge_key")
    return out


async def fetch_edges(
    db: Any,
    *,
    entity: str | None = None,
    relation: str | None = None,
    domain: str | None = None,
    as_of: Any = None,
    org_id: Any = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    q: dict[str, Any] = current_filter(as_of=as_of, org_id=org_id)
    if entity:
        q = {"$and": [q, {"$or": [{"src": entity}, {"dst": entity}]}]}
    if relation:
        q = {"$and": [q, {"relation": relation}]}
    if domain:
        q = {"$and": [q, {"domain": domain}]}
    rows = await db[EDGE_COLLECTION].find(q).sort("observed_at", -1).limit(
        max(1, min(int(limit), 1000))).to_list(1000)
    return [serialize_edge(d) for d in rows]


async def shortest_path(
    db: Any,
    *,
    src: str,
    dst: str,
    max_hops: int = 3,
    as_of: Any = None,
    org_id: Any = None,
) -> dict[str, Any]:
    if src == dst:
        return {"nodes": [src], "edges": [], "hops": 0}
    max_hops = max(1, min(int(max_hops), 4))
    frontier = [src]
    visited = {src}
    parent: dict[str, tuple[str, dict[str, Any]]] = {}
    edges_by_id: dict[str, dict[str, Any]] = {}
    for _ in range(max_hops):
        q = {"$and": [
            current_filter(as_of=as_of, org_id=org_id),
            {"src": {"$in": frontier}},
        ]}
        rows = await db[EDGE_COLLECTION].find(q).limit(5000).to_list(5000)
        next_frontier = []
        for row in rows:
            nxt = row.get("dst")
            if not nxt:
                continue
            edge = serialize_edge(row)
            edges_by_id[edge["id"]] = edge
            if nxt not in visited:
                visited.add(nxt)
                parent[nxt] = (row.get("src"), edge)
                next_frontier.append(nxt)
            if nxt == dst:
                path = _reconstruct(parent, src, dst)
                return {"nodes": path["nodes"], "edges": path["edges"],
                        "hops": len(path["edges"]), "found": True}
        if not next_frontier:
            break
        frontier = next_frontier
    return {"nodes": [], "edges": [], "hops": None, "found": False}


def _reconstruct(parent: dict[str, tuple[str, dict[str, Any]]],
                 src: str, dst: str) -> dict[str, Any]:
    nodes = [dst]
    edges = []
    cur = dst
    while cur != src:
        prev, edge = parent[cur]
        nodes.append(prev)
        edges.append(edge)
        cur = prev
    nodes.reverse()
    edges.reverse()
    return {"nodes": nodes, "edges": edges}
