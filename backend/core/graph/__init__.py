"""Unified cross-graph edge layer.

This is an additive, rebuildable federation index over the existing graphs.
Source collections remain the system of record.
"""
from backend.core.graph.schema import (  # noqa: F401
    EDGE_COLLECTION,
    GRANULARITIES,
    NODE_TYPES,
    RELATIONS,
    SOURCE_TIERS,
    STATUSES,
    build_edge,
    edge_key,
    node_id,
    node_type,
)

__all__ = [
    "EDGE_COLLECTION",
    "GRANULARITIES",
    "NODE_TYPES",
    "RELATIONS",
    "SOURCE_TIERS",
    "STATUSES",
    "build_edge",
    "edge_key",
    "node_id",
    "node_type",
]
