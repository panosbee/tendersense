"""Bounded ego-graph viewport for the unified graph.

The browser never receives the whole graph. It asks for one focus node and a
small neighborhood; the server caps nodes/edges and returns an explicit
`truncated` flag so the UI can ask for expansion instead of showing chaos.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from backend.core.graph.query import current_filter, serialize
from backend.core.ttl_cache import ttl_get, ttl_set

EDGE_COLLECTION = "graph_edges"
MAX_NODES = 300
MAX_EDGES = 2500


def _lens_filter(lens: str) -> dict[str, Any]:
    lens = (lens or "verified").lower()
    if lens == "all":
        return {}
    if lens == "hypothesis":
        return {"status": {"$in": ["hypothesis", "predicted", "inferred"]}}
    return {"status": {"$in": ["observed", "human_verified"]}}


def _node_type(entity_id: str) -> str:
    text = str(entity_id or "")
    if text.startswith("entity:"):
        parts = text.split(":", 2)
        return parts[1] if len(parts) > 1 else "entity"
    return text.split(":", 1)[0] if ":" in text else "entity"


def _fallback_label(entity_id: str) -> str:
    text = str(entity_id or "")
    if text.startswith("company:"):
        return text.split(":", 1)[1]
    if text.startswith("authority:"):
        return text.split(":", 1)[1].replace("_", " ")
    if text.startswith("tender:"):
        return text.rsplit(":", 1)[-1]
    if text.startswith("contract:"):
        return text.split(":", 1)[1]
    if text.startswith("cpv:"):
        return "CPV " + text.split(":", 1)[1]
    if text.startswith("project:"):
        return text.split(":", 1)[1]
    if text.startswith("entity:"):
        return text.rsplit(":", 1)[-1].replace("_", " ")
    return text


async def _labels(db: Any, ids: list[str]) -> dict[str, str]:
    labels = {entity_id: _fallback_label(entity_id) for entity_id in ids}
    vats = [entity_id.split(":", 1)[1] for entity_id in ids
            if entity_id.startswith("company:")]
    if vats:
        rows = await db["market_companies"].find(
            {"vat": {"$in": vats}}, {"vat": 1, "name": 1}).to_list(len(vats))
        for row in rows:
            if row.get("vat") and row.get("name"):
                labels[f"company:{row['vat']}"] = str(row["name"])[:120]
        missing = [vat for vat in vats
                   if labels.get(f"company:{vat}") == vat]
        if missing:
            cards = await db["company_cards"].find(
                {"afm": {"$in": missing}}, {"afm": 1, "name": 1, "name_el": 1}
            ).to_list(len(missing))
            for row in cards:
                if row.get("afm") and (row.get("name_el") or row.get("name")):
                    labels[f"company:{row['afm']}"] = str(
                        row.get("name_el") or row.get("name"))[:120]
    return labels


async def ego_viewport(
    db: Any,
    *,
    focus: str,
    depth: int = 1,
    limit: int = 120,
    lens: str = "verified",
    as_of: Any = None,
    org_id: Any = None,
) -> dict[str, Any]:
    """Return a bounded, evidence-labelled neighborhood around `focus`."""
    depth = max(1, min(int(depth), 2))
    limit = max(20, min(int(limit), MAX_NODES))
    focus = str(focus or "").strip()
    if not focus:
        return {"focus": "", "nodes": [], "edges": [], "truncated": False}

    base = {"$and": [current_filter(as_of=as_of, org_id=org_id),
                     _lens_filter(lens)]}
    frontier = {focus}
    seen_nodes = {focus}
    node_degree: dict[str, int] = {focus: 0}
    edges: dict[str, dict[str, Any]] = {}
    truncated = False

    for _ in range(depth):
        if not frontier or len(seen_nodes) >= limit:
            truncated = truncated or bool(frontier)
            break
        q = {"$and": [
            base,
            {"$or": [{"src": {"$in": list(frontier)}},
                     {"dst": {"$in": list(frontier)}}]},
        ]}
        rows = await db[EDGE_COLLECTION].find(q).limit(MAX_EDGES).to_list(
            MAX_EDGES)
        next_frontier: set[str] = set()
        for row in rows:
            edge = serialize(row)
            edge_id = str(edge.get("id") or edge.get("edge_key")
                           or row.get("_id") or "")
            if edge_id and edge_id not in edges:
                edges[edge_id] = edge
            for endpoint in (row.get("src"), row.get("dst")):
                endpoint = str(endpoint or "")
                if not endpoint:
                    continue
                node_degree[endpoint] = node_degree.get(endpoint, 0) + 1
                if endpoint not in seen_nodes:
                    if len(seen_nodes) >= limit:
                        truncated = True
                        continue
                    seen_nodes.add(endpoint)
                    next_frontier.add(endpoint)
            if len(edges) >= MAX_EDGES:
                truncated = True
                break
        frontier = next_frontier

    ids = list(seen_nodes)
    labels = await _labels(db, ids)
    nodes = [{
        "id": entity_id,
        "label": labels.get(entity_id, _fallback_label(entity_id)),
        "type": _node_type(entity_id),
        "degree": node_degree.get(entity_id, 0),
        "is_focus": entity_id == focus,
    } for entity_id in ids]

    visible_edges = [
        edge for edge in edges.values()
        if str(edge.get("src")) in seen_nodes
        and str(edge.get("dst")) in seen_nodes
    ]
    signal_meta: dict[str, dict[str, Any]] = {}
    for edge in visible_edges:
        props = edge.get("properties") or {}
        for endpoint in (edge.get("src"), edge.get("dst")):
            endpoint = str(endpoint or "")
            if not endpoint.startswith("signal:") or endpoint in signal_meta:
                continue
            evidence = edge.get("evidence") or []
            text = ""
            if evidence and isinstance(evidence[0], dict):
                text = str(evidence[0].get("text") or evidence[0].get("quote") or "")
            text = re.sub(r"^\[[^]]+\]\s*", "", text).strip()
            signal_meta[endpoint] = {
                "label": (text[:110] + "?") if len(text) > 110 else text,
                "description": text[:700] or None,
                "source": props.get("channel_name") or edge.get("source"),
            }
    for node in nodes:
        meta = signal_meta.get(node["id"])
        if meta:
            node["label"] = meta["label"] or node["label"]
            node["description"] = meta["description"]
            node["source"] = meta["source"]
    return {
        "focus": focus,
        "depth": depth,
        "lens": lens,
        "nodes": nodes,
        "edges": visible_edges,
        "truncated": truncated,
        "limits": {"nodes": limit, "edges": MAX_EDGES},
        "tenant": "public" if org_id is None else "org+public",
    }


def _fold_query(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


async def resolve_entities(
    db: Any, query: str, *, limit: int = 8, org_id: Any = None,
) -> dict[str, Any]:
    """Resolve a human name/VAT to canonical graph node ids."""
    raw = str(query or "").strip()
    if not raw:
        return {"nodes": [], "query": raw}
    limit = max(1, min(int(limit), 20))
    key = "graph:resolve:" + str(org_id) + ":" + raw.casefold() + ":" + str(limit)
    cached = ttl_get(key)
    if cached is not None:
        return cached
    found: dict[str, dict[str, Any]] = {}
    vat = "".join(ch for ch in raw if ch.isdigit())
    if len(vat) == 9:
        node = "company:" + vat
        found[node] = {"id": node, "label": vat, "type": "company"}
    escaped = re.escape(raw)
    folded = re.escape(_fold_query(raw))
    authority_rows = await db[EDGE_COLLECTION].find(
        {"$or": [
            {"src": {"$regex": "^authority:.*" + folded, "$options": "i"}},
            {"dst": {"$regex": "^authority:.*" + folded, "$options": "i"}},
        ]},
        {"src": 1, "dst": 1},
    ).limit(30).to_list(30)
    for row in authority_rows:
        for node in (row.get("src"), row.get("dst")):
            node = str(node or "")
            if not node.startswith("authority:") or node in found:
                continue
            found[node] = {
                "id": node,
                "label": _fallback_label(node),
                "type": "authority",
            }
            if len(found) >= limit:
                break
        if len(found) >= limit:
            break
    for row in await db["market_companies"].find(
            {"$or": [{"vat": vat} if len(vat) == 9 else {"vat": "__none__"},
                     {"name": {"$regex": escaped, "$options": "i"}}]},
            {"vat": 1, "name": 1}).limit(limit).to_list(limit):
        if row.get("vat") and row.get("name"):
            node = "company:" + str(row["vat"])
            found.setdefault(node, {
                "id": node, "label": str(row["name"]), "type": "company",
            })
    rows = await db[EDGE_COLLECTION].find(
        {"$or": [
            {"src": {"$regex": folded, "$options": "i"}},
            {"dst": {"$regex": folded, "$options": "i"}},
        ]},
        {"src": 1, "dst": 1},
    ).limit(80).to_list(80)
    for row in rows:
        for node in (row.get("src"), row.get("dst")):
            node = str(node or "")
            if not node or node in found:
                continue
            if len(found) >= limit:
                break
            found[node] = {
                "id": node,
                "label": _fallback_label(node),
                "type": _node_type(node),
            }
        if len(found) >= limit:
            break
    nodes = list(found.values())
    nodes.sort(key=lambda n: (
        {"authority": 0, "company": 1}.get(n.get("type"), 2),
        str(n.get("label") or ""),
    ))
    result = {"nodes": nodes[:limit], "query": raw}
    ttl_set(key, result, 300)
    return result
