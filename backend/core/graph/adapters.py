"""Pure source-to-unified-edge adapters."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from backend.core.graph.schema import (
    authority_node,
    build_edge,
    company_node,
    cpv_node,
    group_node,
    node_id,
    project_node,
    semantic_node,
    signal_node,
    tender_node,
)

_OWNERSHIP_RELATIONS = {
    "SHAREHOLDER_OF", "SUBSIDIARY_OF", "CONTROLLED_BY", "HAS_ROLE",
}
_MARKET_RELATION_MAP = {"AWARDED_TO": "SUPPLIED_TO"}
_TENDER_SOURCE_TIERS = {
    "ppp_unit": "B", "enterprise_greece": "B", "growthfund": "B",
    "greece_20": "B", "espa": "B", "epant": "B", "admie": "B",
    "hdbi": "B", "athex": "B", "eprm": "B", "euro2day": "C",
    "xa_announcements": "B", "telegram": "C", "cyber_otx": "C",
}


def _dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace("Z", "+00:00")
    for candidate in (text, text[:19], text[:10]):
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            continue
    return None


def _company_or_entity(kind: str, value: Any, label: Any = None) -> str | None:
    if kind == "company":
        company = company_node(value)
        if company:
            return company
    return semantic_node("organization", label or value)


def _tender_or_company(kind: str, value: Any, label: Any = None) -> str | None:
    if kind == "company":
        return _company_or_entity("company", value, label)
    if kind == "tender":
        raw = str(value or "")
        if raw.startswith("tender:"):
            return raw
        if ":" in raw:
            source, source_id = raw.split(":", 1)
            return tender_node(source, source_id)
        return tender_node("tender", raw)
    if kind == "cpv":
        return cpv_node(value)
    return node_id(kind, value)


def from_contract(doc: dict[str, Any]) -> list[dict[str, Any]]:
    authority = authority_node(doc.get("organization_name") or doc.get("organization_vat"))
    if not authority:
        return []
    cpvs = []
    value = None
    for obj in doc.get("objects") or []:
        if not isinstance(obj, dict):
            continue
        cpvs.extend(str(c) for c in (obj.get("cpvs") or []) if c)
        if value is None:
            value = obj.get("cost_without_vat")
    value = (doc.get("total_cost_without_vat")
             or doc.get("contract_budget") or value)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for contractor in doc.get("contractors") or []:
        if not isinstance(contractor, dict):
            continue
        company = company_node(contractor.get("vat_number"))
        if not company or company in seen:
            continue
        seen.add(company)
        out.append(build_edge(
            src=company,
            dst=authority,
            relation="AWARDED_CONTRACT_TO",
            domain="procurement",
            source="kimdis_contracts",
            source_id=doc.get("adam"),
            source_tier="A",
            valid_from=doc.get("contract_signed_date"),
            observed_at=doc.get("created_at") or doc.get("fetched_at"),
            temporal_quality="event",
            granularity="event",
            confidence=1.0,
            status="observed",
            evidence=[{"kind": "contract", "id": doc.get("adam")}],
            properties={
                "adam": doc.get("adam"),
                "organization_vat": doc.get("organization_vat"),
                "contractor_name": contractor.get("name"),
                "cpvs": sorted(set(cpvs)),
                "contract_type": doc.get("contract_type"),
                "value_eur": value,
                "signed_at": doc.get("contract_signed_date"),
                "cancelled": doc.get("cancelled"),
            },
            method="exact",
            dataset_version="kimdis_contracts",
        ))
    return out


def from_chain(doc: dict[str, Any], award_dates: dict[str, Any] | None = None) -> dict[str, Any] | None:
    src = doc.get("src") or {}
    dst = doc.get("dst") or {}
    src_type = str(src.get("type") or "")
    dst_type = str(dst.get("type") or "")
    src_id = src.get("id")
    dst_id = dst.get("id")
    if src_type == "tender" and doc.get("source_id"):
        src_id = tender_node(doc.get("source"), doc.get("source_id"))
    if dst_type == "tender" and doc.get("source_id"):
        dst_id = tender_node(doc.get("source"), doc.get("source_id"))
    if src_type == "authority":
        src_id = authority_node(src.get("label") or str(src_id).split(":", 1)[-1])
    if dst_type == "authority":
        dst_id = authority_node(dst.get("label") or str(dst_id).split(":", 1)[-1])
    if src_type == "company":
        src_id = _company_or_entity(
            "company", str(src_id).split(":", 1)[-1], src.get("label"))
    if dst_type == "company":
        dst_id = _company_or_entity(
            "company", str(dst_id).split(":", 1)[-1], dst.get("label"))
    if not src_id or not dst_id or not doc.get("relation"):
        return None
    vf = _dt(doc.get("valid_from"))
    award_key = str(src_id).split(":", 1)[-1]
    award_date = _dt((award_dates or {}).get(award_key))
    if award_date is not None and src_type == "award":
        vf = award_date
    status = "superseded" if doc.get("status") == "superseded" else "observed"
    evidence = []
    if doc.get("source_url"):
        evidence.append({"kind": "source_url", "url": doc["source_url"]})
    if doc.get("evidence_quote"):
        evidence.append({"kind": "quote", "text": str(doc["evidence_quote"])[:500]})
    return build_edge(
        src=str(src_id),
        dst=str(dst_id),
        relation=str(doc["relation"]),
        domain="procurement",
        source=str(doc.get("source") or "chain_edges"),
        source_id=doc.get("source_id"),
        source_url=doc.get("source_url"),
        source_tier="A",
        valid_from=vf,
        valid_to=doc.get("valid_to"),
        observed_at=doc.get("observed_at"),
        temporal_quality="event" if vf else "unknown",
        granularity="event",
        confidence=doc.get("confidence"),
        status=status,
        evidence=evidence,
        properties={
            "tender_id": doc.get("tender_id"),
            "award_date": award_date,
            "method": doc.get("method"),
            "role": doc.get("role"),
            "pct": doc.get("pct"),
        },
        method=doc.get("method"),
        dataset_version="chain_edges",
    )


def from_market(doc: dict[str, Any]) -> dict[str, Any] | None:
    src = _tender_or_company(str(doc.get("src_kind") or ""), doc.get("src_key"), doc.get("src_label"))
    dst = _tender_or_company(str(doc.get("dst_kind") or ""), doc.get("dst_key"), doc.get("dst_label"))
    relation = _MARKET_RELATION_MAP.get(
        str(doc.get("relation") or ""), str(doc.get("relation") or ""))
    if not src or not dst or not relation:
        return None
    vf = _dt(doc.get("last_at"))
    observed = _dt(doc.get("built_at")) or _dt(doc.get("updated_at")) or _dt(doc.get("last_at"))
    evidence = []
    if doc.get("sample_adam"):
        evidence.append({"kind": "contract", "id": doc["sample_adam"]})
    return build_edge(
        src=str(src),
        dst=str(dst),
        relation=relation,
        domain="ownership" if relation in _OWNERSHIP_RELATIONS else "market",
        source=str(doc.get("source") or "market_graph_edges"),
        source_id=doc.get("sample_adam"),
        source_tier="A",
        valid_from=vf,
        observed_at=observed,
        temporal_quality="aggregate",
        granularity="aggregate",
        confidence=0.95,
        status="observed",
        evidence=evidence,
        properties={
            "total_eur": doc.get("total_eur"),
            "n_contracts": doc.get("n_contracts"),
            "decayed_eur": doc.get("decayed_eur"),
            "pct": doc.get("pct"),
            "first_at": doc.get("first_at"),
            "last_at": doc.get("last_at"),
        },
        method=doc.get("method"),
        dataset_version="market_graph_edges",
    )


def from_tender(doc: dict[str, Any], dates: dict[str, Any] | None = None) -> dict[str, Any] | None:
    src = _tender_or_company(str(doc.get("src_kind") or ""), doc.get("src_key"), doc.get("src_label"))
    dst = _tender_or_company(str(doc.get("dst_kind") or ""), doc.get("dst_key"), doc.get("dst_label"))
    relation = str(doc.get("relation") or "")
    if not src or not dst or not relation:
        return None
    date = None
    if relation != "COMPANY_CPV":
        key = (doc.get("src_key") if doc.get("src_kind") == "tender"
               else doc.get("dst_key"))
        date = _dt((dates or {}).get(str(key or "")))
    quality = "event" if date else "snapshot"
    granularity = "aggregate" if relation == "COMPANY_CPV" else quality
    return build_edge(
        src=str(src),
        dst=str(dst),
        relation=relation,
        domain="tender",
        source=str(doc.get("source") or "tender_graph"),
        source_tier="A",
        valid_from=date,
        observed_at=date or doc.get("built_at"),
        temporal_quality=quality,
        granularity=granularity,
        confidence=doc.get("score"),
        status="observed",
        properties={
            "cpv_division": doc.get("cpv_division"),
            "shared_depth": doc.get("shared_depth"),
            "score": doc.get("score"),
            "n_contracts": doc.get("n_contracts"),
            "total_eur": doc.get("total_eur"),
        },
        dataset_version="tender_graph_edges",
    )


def from_semantic(doc: dict[str, Any]) -> dict[str, Any] | None:
    src = semantic_node(
        doc.get("src_type") or "entity",
        doc.get("src_canonical") or doc.get("src_normalized") or doc.get("src_text"),
    )
    dst = semantic_node(
        doc.get("dst_type") or "entity",
        doc.get("dst_canonical") or doc.get("dst_normalized") or doc.get("dst_text"),
    )
    relation = str(doc.get("relation") or "")
    if not src or not dst or not relation:
        return None
    evidence = []
    if doc.get("evidence_quote"):
        evidence.append({"kind": "quote", "text": str(doc["evidence_quote"])[:500]})
    if doc.get("source_id"):
        evidence.append({"kind": "document", "id": doc["source_id"]})
    return build_edge(
        src=str(src),
        dst=str(dst),
        relation=relation,
        domain="semantic",
        source="market_edges",
        source_id=doc.get("source_id"),
        source_tier="D",
        valid_from=doc.get("extracted_at"),
        observed_at=doc.get("extracted_at"),
        temporal_quality="extraction",
        granularity="claim",
        confidence=doc.get("confidence"),
        status="inferred",
        evidence=evidence,
        properties={
            "doc_kind": doc.get("doc_kind"),
            "src_text": doc.get("src_text"),
            "dst_text": doc.get("dst_text"),
        },
        method="llm_adjudicated",
        model=doc.get("model"),
        dataset_version="market_edges",
    )


def from_group(doc: dict[str, Any], parent: dict[str, Any] | None) -> dict[str, Any] | None:
    etype = str(doc.get("entity_type") or "")
    if etype not in ("subsidiary", "participation", "merged") or not parent:
        return None
    org_id = doc.get("org_id")
    src = group_node(org_id, doc.get("key"), doc.get("vat"))
    dst = group_node(org_id, parent.get("key"), parent.get("vat"))
    if not src or not dst:
        return None
    relation = {
        "subsidiary": "SUBSIDIARY_OF",
        "participation": "PARTICIPATION_IN",
        "merged": "MERGED_INTO",
    }[etype]
    verified = str(doc.get("verification_status") or "") == "verified"
    evidence = []
    if doc.get("evidence_url"):
        evidence.append({"kind": "source_url", "url": doc["evidence_url"]})
    return build_edge(
        src=str(src),
        dst=str(dst),
        relation=relation,
        domain="ownership",
        source=str(doc.get("source") or "group_entities"),
        source_id=doc.get("key"),
        source_url=doc.get("evidence_url"),
        source_tier="A" if verified else "B",
        observed_at=doc.get("updated_at"),
        temporal_quality="snapshot",
        granularity="claim",
        confidence=1.0 if verified else 0.6,
        status="human_verified" if verified else "hypothesis",
        tenant_scope="org",
        org_id=org_id,
        evidence=evidence,
        properties={
            "ownership_pct": doc.get("ownership_pct"),
            "ownership_direct_pct": doc.get("ownership_direct_pct"),
            "ownership_indirect_pct": doc.get("ownership_indirect_pct"),
            "consolidation": doc.get("consolidation"),
            "verification_status": doc.get("verification_status"),
            "country": doc.get("country"),
            "role": doc.get("role"),
        },
        dataset_version="group_entities",
    )


def from_dark(doc: dict[str, Any]) -> list[dict[str, Any]]:
    source_type = str(doc.get("source_type") or "darkweb")
    source_id = str(doc.get("_id") or "")
    src = signal_node(source_type, source_id)
    if not src:
        return []
    out: list[dict[str, Any]] = []
    text = str(doc.get("text") or "")[:500]
    for ent in doc.get("linked_entities") or []:
        if not isinstance(ent, dict):
            continue
        afm = str(ent.get("afm") or "").strip()
        name = str(ent.get("name") or "").strip()
        dst = company_node(afm) if afm else semantic_node(
            "organization", name)
        if not dst or len(name) < 3 and not afm:
            continue
        out.append(build_edge(
            src=src,
            dst=dst,
            relation="MENTIONED_IN",
            domain="intel",
            source=source_type,
            source_id=source_id,
            source_url=doc.get("source_url"),
            source_tier="C",
            valid_from=doc.get("published_at") or doc.get("collected_at"),
            observed_at=doc.get("collected_at"),
            temporal_quality="event",
            granularity="claim",
            confidence=0.8 if afm else 0.4,
            status="observed" if afm else "hypothesis",
            evidence=[{"kind": "quote", "text": text}],
            properties={
                "channel_name": doc.get("channel_name"),
                "themes": doc.get("themes") or [],
                "raw_credibility": doc.get("raw_credibility"),
                "link_via": ent.get("via"),
            },
            dataset_version="dark_signals_raw",
        ))
    return out


def from_invest_signal(doc: dict[str, Any]) -> dict[str, Any] | None:
    project = doc.get("linked_to_project")
    if not project or project == "QUEUE":
        return None
    source = str(doc.get("source") or "invest_signal")
    src = signal_node(source, doc.get("source_id"))
    dst = project_node(project)
    if not src or not dst:
        return None
    confidence = doc.get("link_confidence")
    link_method = str(doc.get("link_method") or "")
    linked = (confidence is not None and float(confidence) >= 0.8
              and link_method != "llm")
    observed = doc.get("observed_at") or doc.get("first_seen") or doc.get("updated_at")
    return build_edge(
        src=src,
        dst=dst,
        relation="SIGNAL_LINKED_TO_PROJECT",
        domain="intel",
        source=source,
        source_id=doc.get("source_id"),
        source_url=doc.get("source_url"),
        source_tier=_TENDER_SOURCE_TIERS.get(source, "C"),
        valid_from=observed,
        observed_at=observed,
        temporal_quality="event" if observed else "unknown",
        granularity="claim",
        confidence=confidence,
        status="observed" if linked else "hypothesis",
        evidence=[{"kind": "signal", "text": str(doc.get("title") or "")[:300]}],
        properties={
            "signal_type": doc.get("signal_type"),
            "stage": doc.get("stage"),
            "link_method": doc.get("link_method"),
        },
        dataset_version="invest_signals",
    )


def from_project(doc: dict[str, Any]) -> list[dict[str, Any]]:
    project = project_node(doc.get("key"))
    if not project:
        return []
    out: list[dict[str, Any]] = []
    for stage in doc.get("stage_history") or []:
        if not isinstance(stage, dict) or not stage.get("stage"):
            continue
        stage_id = f"stage:{stage['stage']}"
        source = str(stage.get("source") or "project_graph")
        source_id = stage.get("source_id")
        common = {
            "source": source,
            "source_id": source_id,
            "source_tier": "A",
            "valid_from": stage.get("date"),
            "observed_at": stage.get("date"),
            "temporal_quality": "event",
            "granularity": "event",
            "status": "observed",
            "properties": {
                "stage": stage.get("stage"),
                "title": str(stage.get("title") or "")[:300],
                "confidence": stage.get("confidence"),
            },
            "dataset_version": "projects",
        }
        out.append(build_edge(
            src=project, dst=stage_id, relation="HAS_STAGE", domain="project",
            **common,
        ))
        if source_id:
            document = f"document:{source}:{source_id}"
            out.append(build_edge(
                src=project, dst=document, relation="HAS_DOCUMENT",
                domain="project", **common,
            ))
    return out
