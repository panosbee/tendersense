"""Schema, canonical node IDs and relation ontology for the unified graph."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

from backend.core.market_graph.companies import normalize_vat
from backend.core.semantic.canonical import canonical_key, normalize_entity

EDGE_COLLECTION = "graph_edges"

NODE_TYPES = (
    "company", "authority", "tender", "award", "contract", "payments",
    "person", "cpv", "project", "stage", "document", "signal", "event",
    "country", "product", "organization", "threat_actor", "ttp", "org",
)

SOURCE_TIERS = ("A", "B", "C", "D")
STATUSES = (
    "observed", "inferred", "predicted", "hypothesis", "human_verified",
    "superseded",
)
TEMPORAL_QUALITIES = ("event", "aggregate", "snapshot", "extraction", "unknown")
GRANULARITIES = ("event", "aggregate", "snapshot", "claim")

_TENDER_PREFIX = "tender:"
_SIGNAL_PREFIX = "signal:"


def _now() -> datetime:
    return datetime.now(timezone.utc)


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


def _key(value: Any, limit: int = 240) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())[:limit]


def company_node(vat: Any) -> str | None:
    normalized = normalize_vat(vat)
    if len(normalized) == 9 and normalized.isdigit():
        return f"company:{normalized}"
    return None


def authority_node(name: Any) -> str | None:
    key = canonical_key("organization", str(name or ""))
    if not key:
        key = normalize_entity(str(name or ""))
    return f"authority:{key}" if key else None


def tender_node(source: Any, source_id: Any) -> str | None:
    source = _key(source, 60)
    source_id = _key(source_id, 160)
    if not source or not source_id:
        return None
    return f"tender:{source}:{source_id}"


def cpv_node(code: Any) -> str | None:
    digits = re.sub(r"\D", "", str(code or ""))
    return f"cpv:{digits}" if len(digits) >= 2 else None


def semantic_node(entity_type: Any, value: Any) -> str | None:
    etype = _key(entity_type, 40) or "entity"
    key = canonical_key(etype, str(value or "")) or normalize_entity(str(value or ""))
    return f"entity:{etype}:{key}" if key else None


def signal_node(source: Any, source_id: Any) -> str | None:
    source = _key(source, 60)
    source_id = _key(source_id, 160)
    if not source or not source_id:
        return None
    return f"signal:{source}:{source_id}"


def project_node(key: Any) -> str | None:
    key = _key(key, 240)
    return f"project:{key}" if key else None


def group_node(org_id: Any, key: Any, vat: Any = None) -> str | None:
    company = company_node(vat)
    if company:
        return company
    key = _key(key, 120)
    if not key:
        return None
    return f"org:{_key(org_id, 80)}:entity:{key}"


def node_id(kind: str, value: Any, **kwargs: Any) -> str | None:
    if kind == "company":
        return company_node(value)
    if kind == "authority":
        return authority_node(value)
    if kind == "tender":
        if isinstance(value, str) and value.startswith(_TENDER_PREFIX):
            return value
        return tender_node(kwargs.get("source"), value)
    if kind == "cpv":
        return cpv_node(value)
    if kind == "signal":
        if isinstance(value, str) and value.startswith(_SIGNAL_PREFIX):
            return value
        return signal_node(kwargs.get("source"), value)
    if kind == "project":
        if isinstance(value, str) and value.startswith("project:"):
            return value
        return project_node(value)
    if kind == "entity":
        return semantic_node(kwargs.get("entity_type") or "entity", value)
    if kind in NODE_TYPES:
        key = _key(value)
        return f"{kind}:{key}" if key else None
    return None


def node_type(entity_id: Any) -> str | None:
    text = str(entity_id or "")
    if text.startswith("entity:"):
        parts = text.split(":", 2)
        return parts[1] if len(parts) > 1 else "entity"
    if text.startswith("org:"):
        return "org"
    return text.split(":", 1)[0] if ":" in text else None


def _relation_spec(relation: str) -> dict[str, Any]:
    return RELATIONS.get(relation) or {
        "domain": "unknown", "src": None, "dst": None,
        "tier": "D", "inverse": None, "transitive": False,
    }


def build_edge(
    *,
    src: str,
    dst: str,
    relation: str,
    domain: str | None = None,
    source: str = "",
    source_id: str | None = None,
    source_url: str | None = None,
    source_tier: str | None = None,
    valid_from: Any = None,
    valid_to: Any = None,
    observed_at: Any = None,
    temporal_quality: str = "unknown",
    granularity: str = "event",
    confidence: float | None = None,
    status: str = "observed",
    tenant_scope: str = "public",
    org_id: Any = None,
    evidence: list[dict[str, Any]] | None = None,
    properties: dict[str, Any] | None = None,
    method: str | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
    dataset_version: str = "unified-v1",
) -> dict[str, Any]:
    spec = _relation_spec(relation)
    domain = domain or spec["domain"]
    source_tier = source_tier or spec["tier"]
    if source_tier not in SOURCE_TIERS:
        source_tier = "D"
    if status not in STATUSES:
        raise ValueError(f"invalid edge status: {status}")
    if temporal_quality not in TEMPORAL_QUALITIES:
        raise ValueError(f"invalid temporal_quality: {temporal_quality}")
    if granularity not in GRANULARITIES:
        raise ValueError(f"invalid granularity: {granularity}")
    if tenant_scope == "org" and org_id is None:
        raise ValueError("org edge requires org_id")
    vf = _dt(valid_from)
    vt = _dt(valid_to)
    observed = _dt(observed_at) or _now()
    time_bucket = (vf.isoformat()
                   if temporal_quality == "event" and vf
                   else "snapshot")
    identity = {
        "domain": domain,
        "src": src,
        "dst": dst,
        "relation": relation,
        "granularity": granularity,
        "source": source,
        "tenant_scope": tenant_scope,
        "org_id": str(org_id) if org_id is not None else None,
        "time_bucket": time_bucket,
    }
    if domain == "semantic" and source_id:
        identity["source_id"] = str(source_id)
    identity_key = hashlib.sha256(
        json.dumps(identity, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    canon = {k: v for k, v in identity.items()
             if k not in ("source", "source_id")}
    canonical_key = hashlib.sha256(
        json.dumps(canon, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    body = {
        "src": src,
        "dst": dst,
        "src_type": node_type(src),
        "dst_type": node_type(dst),
        "relation": relation,
        "domain": domain,
        "source": source,
        "source_id": source_id,
        "source_url": source_url,
        "source_tier": source_tier,
        "valid_from": vf,
        "valid_to": vt,
        "observed_at": observed,
        "temporal_quality": temporal_quality,
        "granularity": granularity,
        "confidence": float(confidence) if confidence is not None else None,
        "status": status,
        "tenant_scope": tenant_scope,
        "org_id": org_id,
        "evidence": evidence or [],
        "properties": properties or {},
        "method": method,
        "model": model,
        "prompt_version": prompt_version,
        "dataset_version": dataset_version,
    }
    hash_body = {k: v for k, v in body.items() if k != "observed_at"}
    content_hash = hashlib.sha256(
        json.dumps(hash_body, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return {
        **body,
        "identity_key": identity_key,
        "canonical_key": canonical_key,
        "content_hash": content_hash,
        "edge_key": (
            hashlib.sha256(
                f"{identity_key}:{content_hash}".encode("utf-8")
            ).hexdigest()
            if temporal_quality == "event"
            else identity_key
        ),
        "supersedes": None,
        "superseded_by": None,
        "created_at": _now(),
        "updated_at": _now(),
    }


def edge_key(edge: dict[str, Any]) -> str:
    return str(edge.get("edge_key") or "")


RELATIONS: dict[str, dict[str, Any]] = {
    "PUBLISHED_BY": {"domain": "procurement", "src": ("tender",), "dst": ("authority",), "tier": "A", "inverse": "PUBLISHED", "transitive": False},
    "HAS_CPV": {"domain": "procurement", "src": ("tender",), "dst": ("cpv",), "tier": "A", "inverse": None, "transitive": False},
    "AWARDED_TO": {"domain": "procurement", "src": ("tender", "award", "contract"), "dst": ("company",), "tier": "A", "inverse": "AWARDED", "transitive": False},
    "AWARDED_AS": {"domain": "procurement", "src": ("tender",), "dst": ("award",), "tier": "A", "inverse": "AWARD_OF", "transitive": False},
    "FORMALIZED_BY": {"domain": "procurement", "src": ("award",), "dst": ("contract",), "tier": "A", "inverse": "FORMALIZES", "transitive": False},
    "PAID_BY": {"domain": "procurement", "src": ("contract", "payments"), "dst": ("payments", "contract"), "tier": "A", "inverse": None, "transitive": False},
    "SUPPLIED_BY": {"domain": "procurement", "src": ("contract",), "dst": ("company",), "tier": "A", "inverse": "SUPPLIES", "transitive": False},
    "SUPPLIED_TO": {"domain": "market", "src": ("company",), "dst": ("authority",), "tier": "A", "inverse": None, "transitive": False},
    "AWARDED_CONTRACT_TO": {"domain": "procurement", "src": ("company",), "dst": ("authority",), "tier": "A", "inverse": None, "transitive": False},
    "HAS_STAGE": {"domain": "project", "src": ("project",), "dst": ("stage",), "tier": "A", "inverse": None, "transitive": False},
    "HAS_DOCUMENT": {"domain": "project", "src": ("project",), "dst": ("document",), "tier": "A", "inverse": None, "transitive": False},
    "SHAREHOLDER_OF": {"domain": "ownership", "src": ("company", "person"), "dst": ("company",), "tier": "A", "inverse": "SHAREHOLDERS", "transitive": True},
    "SUBSIDIARY_OF": {"domain": "ownership", "src": ("company", "org"), "dst": ("company", "org"), "tier": "B", "inverse": "HAS_SUBSIDIARY", "transitive": True},
    "CONTROLLED_BY": {"domain": "ownership", "src": ("company",), "dst": ("company", "person"), "tier": "A", "inverse": "CONTROLS", "transitive": True},
    "HAS_ROLE": {"domain": "ownership", "src": ("person",), "dst": ("company",), "tier": "A", "inverse": None, "transitive": False},
    "PARTICIPATION_IN": {"domain": "ownership", "src": ("company", "org"), "dst": ("company", "org"), "tier": "B", "inverse": "HAS_PARTICIPATION", "transitive": False},
    "MERGED_INTO": {"domain": "ownership", "src": ("company", "org"), "dst": ("company", "org"), "tier": "B", "inverse": None, "transitive": False},
    "PARTNERED_WITH": {"domain": "market", "src": ("company",), "dst": ("company",), "tier": "A", "inverse": "PARTNERED_WITH", "transitive": False},
    "CO_BID_WITH": {"domain": "market", "src": ("company",), "dst": ("company",), "tier": "A", "inverse": "CO_BID_WITH", "transitive": False},
    "TENDER_CPV": {"domain": "tender", "src": ("tender",), "dst": ("cpv",), "tier": "A", "inverse": None, "transitive": False},
    "COMPANY_CPV": {"domain": "tender", "src": ("company",), "dst": ("cpv",), "tier": "A", "inverse": None, "transitive": False},
    "TENDER_SIMILAR_TO": {"domain": "tender", "src": ("tender",), "dst": ("tender",), "tier": "A", "inverse": "TENDER_SIMILAR_TO", "transitive": False},
    "PROCURES": {"domain": "semantic", "src": ("organization", "authority"), "dst": ("product", "service"), "tier": "D", "inverse": None, "transitive": False},
    "SUPPLIES": {"domain": "semantic", "src": ("organization", "company"), "dst": ("product", "service"), "tier": "D", "inverse": None, "transitive": False},
    "FUNDED_BY": {"domain": "semantic", "src": ("project", "organization"), "dst": ("organization",), "tier": "D", "inverse": None, "transitive": False},
    "REGULATED_BY": {"domain": "semantic", "src": ("organization", "product", "service"), "dst": ("organization",), "tier": "D", "inverse": None, "transitive": False},
    "LOCATED_IN": {"domain": "semantic", "src": ("organization", "company"), "dst": ("country", "entity"), "tier": "D", "inverse": None, "transitive": False},
    "PART_OF": {"domain": "semantic", "src": ("project", "organization"), "dst": ("project", "organization"), "tier": "D", "inverse": None, "transitive": True},
    "EXPIRES_AT": {"domain": "semantic", "src": ("contract",), "dst": ("event",), "tier": "D", "inverse": None, "transitive": False},
    "CERTIFIED_BY": {"domain": "semantic", "src": ("organization", "product"), "dst": ("organization",), "tier": "D", "inverse": None, "transitive": False},
    "MENTIONED_IN": {"domain": "intel", "src": ("signal",), "dst": ("company", "entity", "organization"), "tier": "C", "inverse": None, "transitive": False},
    "SIGNAL_LINKED_TO_PROJECT": {"domain": "intel", "src": ("signal",), "dst": ("project",), "tier": "C", "inverse": None, "transitive": False},
    "DIPLOMATIC_TENSION_WITH": {"domain": "macro", "src": ("country",), "dst": ("country",), "tier": "B", "inverse": "DIPLOMATIC_TENSION_WITH", "transitive": False},
    "TRADE_FLOW_TO": {"domain": "macro", "src": ("country",), "dst": ("country",), "tier": "B", "inverse": None, "transitive": False},
    "EXPORT_RESTRICTION_TO": {"domain": "macro", "src": ("country",), "dst": ("country",), "tier": "A", "inverse": None, "transitive": False},
    "TARIFF_ON": {"domain": "macro", "src": ("country",), "dst": ("country",), "tier": "A", "inverse": None, "transitive": False},
    "ATTRIBUTED_TO": {"domain": "intel", "src": ("threat_actor",), "dst": ("country",), "tier": "C", "inverse": None, "transitive": False},
}
