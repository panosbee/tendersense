"""Aggregated graph overview for large-scale LOD.

Only aggregated type/domain counts leave the server. The UI never asks for
1.6M nodes; it asks for a market map, then focuses on a real entity.
"""
from __future__ import annotations

from typing import Any

from backend.core.graph.query import current_filter
from backend.core.graph.schema import EDGE_COLLECTION
from backend.core.graph.viewport import _labels
from backend.core.ttl_cache import ttl_get, ttl_set


_TYPE_LABELS = {
    "company": "Εταιρείες",
    "authority": "Φορείς",
    "tender": "Διαγωνισμοί",
    "award": "Αναθέσεις",
    "contract": "Συμβάσεις",
    "cpv": "CPV",
    "project": "Έργα",
    "signal": "Σήματα",
    "person": "Πρόσωπα",
    "org": "Οργανισμοί",
    "document": "Έγγραφα",
    "entity": "Entities",
    "stage": "Στάδια", "organization": "Οργανισμοί",
    "location": "Τοποθεσίες", "product": "Προϊόντα",
    "regulation": "Ρυθμίσεις", "service": "Υπηρεσίες",
    "facility": "Εγκαταστάσεις",
}
_DOMAIN_LABELS = {
    "procurement": "Procurement",
    "market": "Market",
    "tender": "Tender",
    "project": "Project",
    "ownership": "Ownership",
    "semantic": "Semantic",
    "intel": "Intel",
}


def _label(value: str) -> str:
    return _TYPE_LABELS.get(value, value or "Άγνωστο")


async def overview_clusters(
    db: Any,
    *,
    as_of: Any = None,
    org_id: Any = None,
    limit: int = 80,
) -> dict[str, Any]:
    limit = max(10, min(int(limit), 200))
    cache_key = "graph:overview:" + str(org_id) + ":" + str(as_of) + ":" + str(limit)
    cached = ttl_get(cache_key)
    if cached is not None:
        return cached
    pipeline = [
        {"$match": current_filter(as_of=as_of, org_id=org_id)},
        {"$group": {
            "_id": {
                "src_type": "$src_type",
                "dst_type": "$dst_type",
                "domain": "$domain",
            },
            "count": {"$sum": 1},
            "verified": {"$sum": {
                "$cond": [{"$in": ["$status", ["observed", "human_verified"]]}, 1, 0]
            }},
        }},
        {"$sort": {"count": -1}},
        {"$limit": limit},
    ]
    rows = await db[EDGE_COLLECTION].aggregate(pipeline, allowDiskUse=True).to_list(limit)
    counts: dict[str, int] = {}
    domain_counts: dict[str, int] = {}
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    total = 0

    for index, row in enumerate(rows):
        group = row.get("_id") or {}
        src_type = str(group.get("src_type") or "unknown")
        dst_type = str(group.get("dst_type") or "unknown")
        domain = str(group.get("domain") or "unknown")
        count = int(row.get("count") or 0)
        total += count
        counts[src_type] = counts.get(src_type, 0) + count
        counts[dst_type] = counts.get(dst_type, 0) + count
        domain_counts[domain] = domain_counts.get(domain, 0) + count
        for entity_type in (src_type, dst_type):
            node_id = "type:" + entity_type
            if node_id not in nodes:
                nodes[node_id] = {
                    "id": node_id,
                    "label": _label(entity_type),
                    "type": entity_type,
                    "count": 0,
                    "degree": 0,
                    "is_focus": False,
                }
            nodes[node_id]["count"] += count
            nodes[node_id]["degree"] += count
        edges.append({
            "id": "agg:" + str(index),
            "src": "type:" + src_type,
            "dst": "type:" + dst_type,
            "relation": domain,
            "count": count,
            "verified": int(row.get("verified") or 0),
            "status": "observed",
            "source_tier": "A",
            "domain": domain,
        })

    result = {
        "mode": "overview",
        "nodes": list(nodes.values()),
        "edges": edges,
        "total_edges": total,
        "domain_counts": domain_counts,
        "truncated": len(rows) >= limit,
        "limit": limit,
        "as_of": as_of,
        "note": ("Aggregated LOD map: nodes are entity types, edges are "
                 "aggregated relation counts. Focus an entity for evidence."),
    }
    ttl_set(cache_key, result, 300)
    return result


async def top_entities_for_type(
    db: Any,
    entity_type: str,
    *,
    limit: int = 30,
    as_of: Any = None,
    org_id: Any = None,
) -> dict[str, Any]:
    """Top nodes of one entity type for LOD drilldown."""
    entity_type = str(entity_type or "").strip().lower()[:40]
    if not entity_type:
        return {"type": "", "nodes": [], "truncated": False}
    limit = max(5, min(int(limit), 100))
    cache_key = ("graph:type:" + entity_type + ":" + str(org_id) + ":"
                 + str(as_of) + ":" + str(limit))
    cached = ttl_get(cache_key)
    if cached is not None:
        return cached
    pipeline = [
        {"$match": {"$and": [
            current_filter(as_of=as_of, org_id=org_id),
            {"$or": [{"src_type": entity_type}, {"dst_type": entity_type}]},
        ]}},
        {"$project": {
            "node": {"$cond": [
                {"$eq": ["$src_type", entity_type]}, "$src", "$dst",
            ]},
        }},
        {"$group": {"_id": "$node", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
        {"$limit": limit + 1},
    ]
    rows = await db[EDGE_COLLECTION].aggregate(
        pipeline, allowDiskUse=True).to_list(limit + 1)
    truncated = len(rows) > limit
    rows = rows[:limit]
    ids = [str(row.get("_id")) for row in rows if row.get("_id")]
    labels = await _labels(db, ids)
    nodes = [{
        "id": node_id,
        "label": labels.get(node_id, node_id),
        "type": entity_type,
        "count": int(row.get("count") or 0),
    } for row, node_id in zip(rows, ids)]
    result = {
        "type": entity_type,
        "label": _label(entity_type),
        "nodes": nodes,
        "truncated": truncated,
        "limit": limit,
        "note": "Top nodes by incident edge count; click one to focus its evidence graph.",
    }
    ttl_set(cache_key, result, 300)
    return result
