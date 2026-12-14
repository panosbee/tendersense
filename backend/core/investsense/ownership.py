"""Ownership/people adapters and fuzzy review queue (step 2).

Sources:
- normalized GEMI persons stored on ``market_companies.gemi.persons``
- already-materialized deterministic ownership in ``market_graph_edges``
- GLEIF parent candidates (queued for review, never auto-facts)

No network call is made on a drawer/chain request. GLEIF enrichment is explicit
and writes only review candidates.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.core.market_graph.companies import normalize_vat
from backend.core.market_graph.gemi_owners import person_key

REVIEW = "graph_review_queue"
REL_SHAREHOLDER_OF = "SHAREHOLDER_OF"
REL_SUBSIDIARY_OF = "SUBSIDIARY_OF"
REL_CONTROLLED_BY = "CONTROLLED_BY"
REL_HAS_ROLE = "HAS_ROLE"
PERSON_PREFIX = "person:"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _node(ntype: str, key: str, label: str, **meta: Any) -> dict[str, Any]:
    key = str(key or "").strip()
    for prefix in ("person:", "company:", "organization:"):
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    return {"id": f"{ntype}:{key}", "type": ntype,
            "label": str(label or key)[:240], **meta}


def _edge(src: dict[str, Any], dst: dict[str, Any], relation: str, *,
          pct: float | None = None, source: str, method: str,
          confidence: float = 1.0, role: str | None = None,
          evidence: str = "") -> dict[str, Any]:
    return {
        "src": src, "dst": dst, "relation": relation,
        "pct": pct, "role": role, "source": source, "method": method,
        "confidence": confidence, "evidence": evidence,
    }


def ownership_from_market_company(doc: dict[str, Any]) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]]]:
    """Pure mapping of stored GEMI persons to person/company links."""
    vat = normalize_vat(doc.get("vat") or "")
    name = str(doc.get("name") or "").strip()
    if not vat:
        return [], []
    company = _node("company", vat, name or f"Company {vat}", vat=vat)
    nodes = [company]
    edges: list[dict[str, Any]] = []
    for p in ((doc.get("gemi") or {}).get("persons") or []):
        if not isinstance(p, dict):
            continue
        pname = str(p.get("name") or "").strip()
        if len(pname) < 3:
            continue
        key = person_key(pname)
        if not key:
            continue
        person = _node("person", key, pname, role=p.get("role"))
        nodes.append(person)
        raw_pct = p.get("pct")
        try:
            pct = float(raw_pct) if raw_pct is not None else None
        except (TypeError, ValueError):
            pct = None
        if pct is not None and pct > 0:
            edges.append(_edge(
                person, company, REL_SHAREHOLDER_OF, pct=pct,
                source="gemi_api", method="deterministic",
                confidence=0.9, role=p.get("role"),
                evidence=f"GEMI: {pct:g}%"))
            if pct >= 50:
                edges.append(_edge(
                    company, person, REL_CONTROLLED_BY, pct=pct,
                    source="gemi_api", method="deterministic",
                    confidence=0.85, role=p.get("role"),
                    evidence=f"GEMI control: {pct:g}%"))
        elif p.get("role"):
            edges.append(_edge(
                person, company, REL_HAS_ROLE, source="gemi_api",
                method="deterministic", confidence=0.75,
                role=str(p.get("role"))[:90]))
    return nodes, edges


def ownership_from_market_edges(rows: list[dict[str, Any]]) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]]]:
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    for e in rows:
        skey = str(e.get("src_key") or "").strip()
        dkey = str(e.get("dst_key") or "").strip()
        rel = str(e.get("relation") or "")
        if not skey or not dkey or rel not in {
                REL_SHAREHOLDER_OF, REL_SUBSIDIARY_OF}:
            continue
        st = str(e.get("src_kind") or "company")
        dt = str(e.get("dst_kind") or "company")
        src = _node(st, skey, e.get("src_label") or skey)
        dst = _node(dt, dkey, e.get("dst_label") or dkey)
        nodes[src["id"]] = src
        nodes[dst["id"]] = dst
        pct = e.get("pct")
        edges.append(_edge(
            src, dst, rel, pct=float(pct) if pct is not None else None,
            source=str(e.get("source") or "market_graph_edges"),
            method=str(e.get("method") or "deterministic"),
            confidence=float(e.get("confidence") or 0.9),
            role=e.get("role"),
            evidence=str(e.get("evidence") or "")[:500]))
    return list(nodes.values()), edges


async def load_ownership(db: Any, vat: str, name: str = "") -> tuple[
        list[dict[str, Any]], list[dict[str, Any]]]:
    """Read-only ownership adapter used by the chain resolver."""
    vat = normalize_vat(vat)
    if not vat:
        return [], []
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    try:
        doc = await db["market_companies"].find_one(
            {"vat": vat},
            {"vat": 1, "name": 1, "gemi.persons": 1})
        if doc:
            n, e = ownership_from_market_company(doc)
            nodes += n
            edges += e
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Ownership] company {} failed: {}", vat, exc)
    try:
        rows = await db["market_graph_edges"].find(
            {"$or": [{"src_key": vat}, {"dst_key": vat}],
             "relation": {"$in": [REL_SHAREHOLDER_OF, REL_SUBSIDIARY_OF]}},
            {"src_key": 1, "dst_key": 1, "src_kind": 1, "dst_kind": 1,
             "src_label": 1, "dst_label": 1, "relation": 1, "pct": 1,
             "source": 1, "method": 1, "confidence": 1, "role": 1,
             "evidence_quote": 1},
        ).limit(80).to_list(80)
        n, e = ownership_from_market_edges(rows)
        nodes += n
        edges += e
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Ownership] edges {} failed: {}", vat, exc)
    return nodes, edges


def _candidate_key(doc: dict[str, Any]) -> str:
    raw = json.dumps([
        doc.get("src"), doc.get("dst"), doc.get("relation"),
        doc.get("source"), doc.get("source_id"),
    ], ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def enqueue_candidate(db: Any, candidate: dict[str, Any]) -> bool:
    """Queue a fuzzy/ambiguous ownership candidate; never writes a fact."""
    if not candidate.get("src") or not candidate.get("dst"):
        return False
    key = _candidate_key(candidate)
    now = _now()
    doc = {
        "_id": key,
        "kind": "ownership",
        "status": "pending",
        "created_at": now,
        "updated_at": now,
        **candidate,
    }
    try:
        res = await db[REVIEW].update_one(
            {"_id": key}, {"$setOnInsert": doc}, upsert=True)
        return bool(res.upserted_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Ownership] review enqueue failed: {}", exc)
        return False


async def list_review(db: Any, *, status: str = "pending",
                      limit: int = 100) -> list[dict[str, Any]]:
    rows = await db[REVIEW].find({"kind": "ownership", "status": status}).sort(
        "created_at", -1).limit(max(1, min(200, limit))).to_list(200)
    for r in rows:
        r["id"] = str(r.pop("_id"))
    return rows


def _review_pct(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        pct = float(str(value).replace("%", "").replace(",", "."))
    except (TypeError, ValueError):
        return None
    return pct if 0 < pct <= 100 else None


def _review_node_key(node: dict[str, Any]) -> tuple[str, str]:
    raw = str(node.get("id") or "").strip()
    if ":" in raw:
        prefix, key = raw.split(":", 1)
        if prefix not in {"person", "company"}:
            return "", ""
    else:
        prefix, key = str(node.get("type") or ""), raw
    key = key.strip()
    if prefix == "company":
        key = normalize_vat(node.get("vat") or key) or key
    return prefix, key


async def _materialize_review(db: Any, review_id: str,
                              candidate: dict[str, Any],
                              decided_by: Any = None) -> bool:
    relation = str(candidate.get("relation") or "")
    if relation not in {REL_SHAREHOLDER_OF, REL_SUBSIDIARY_OF}:
        return False
    src = candidate.get("src") if isinstance(candidate.get("src"), dict) else {}
    dst = candidate.get("dst") if isinstance(candidate.get("dst"), dict) else {}
    src_kind, src_key = _review_node_key(src)
    dst_kind, dst_key = _review_node_key(dst)
    if not src_kind or not dst_kind or not src_key or not dst_key:
        return False
    pct = _review_pct(candidate.get("pct"))
    if relation == REL_SHAREHOLDER_OF and pct is None:
        return False
    src_edge_key = f"person:{src_key}" if src_kind == "person" else src_key
    dst_edge_key = f"person:{dst_key}" if dst_kind == "person" else dst_key
    edge = {
        "src_kind": src_kind, "src_key": src_edge_key,
        "src_label": str(src.get("label") or src_key)[:160],
        "dst_kind": dst_kind, "dst_key": dst_edge_key,
        "dst_label": str(dst.get("label") or dst_key)[:160],
        "relation": relation,
        "pct": pct,
        "role": candidate.get("role"),
        "source": str(candidate.get("source") or "human_review"),
        "method": "human_reviewed",
        "confidence": float(candidate.get("confidence") or 0.6),
        "evidence": str(candidate.get("evidence") or "")[:500],
        "evidence_quote": str(candidate.get("evidence") or "")[:500],
        "source_url": candidate.get("source_url"),
        "review_id": review_id,
        "decided_by": decided_by,
        "updated_at": _now(),
    }
    try:
        from pymongo import UpdateOne

        await db["market_graph_edges"].bulk_write([UpdateOne(
            {"src_key": src_edge_key, "dst_key": dst_edge_key,
             "relation": relation},
            {"$set": edge}, upsert=True)])
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Ownership] review materialize failed: {}", exc)
        return False


async def decide_review(db: Any, review_id: str, *, accept: bool,
                        decided_by: Any = None) -> bool:
    candidate = await db[REVIEW].find_one(
        {"_id": review_id, "status": "pending"}) if accept else None
    res = await db[REVIEW].update_one(
        {"_id": review_id, "status": "pending"},
        {"$set": {"status": "approved" if accept else "rejected",
                  "decided_by": decided_by, "decided_at": _now()}},
    )
    if res.modified_count and accept and candidate:
        await _materialize_review(db, review_id, candidate, decided_by)
    return res.modified_count > 0


async def gleif_candidates(
    db: Any, *, name: str, vat: str = "", use_llm: bool = False,
) -> dict[str, Any]:
    """Explicit GLEIF enrichment: queue parent candidates, no auto-edge."""
    if not (name or "").strip():
        return {"queued": 0, "reason": "name required"}
    try:
        from backend.core.investsense.gleif import company_identity

        ident = await company_identity(name, use_llm=use_llm)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Ownership] GLEIF {} failed: {}", name, exc)
        return {"queued": 0, "error": str(exc)[:200]}
    if not ident.get("found"):
        return {"queued": 0, "reason": ident.get("reason")}
    company = {"id": f"company:{normalize_vat(vat) or name}",
               "type": "company", "label": name[:240],
               "vat": normalize_vat(vat) or None}
    queued = 0
    for key, relation in (("direct_parent", "SUBSIDIARY_OF"),
                          ("ultimate_parent", "ULTIMATE_PARENT")):
        p = ident.get(key)
        if not isinstance(p, dict) or not p.get("name"):
            continue
        parent_key = str(p.get("lei") or p.get("name"))[:120]
        parent = {"id": f"company:{parent_key}", "type": "company",
                  "label": str(p.get("name"))[:240], "lei": p.get("lei")}
        if await enqueue_candidate(db, {
            "src": company, "dst": parent, "relation": relation,
            "source": "gleif", "source_id": p.get("lei"),
            "source_url": ident.get("record_url"),
            "confidence": 0.6,
            "evidence": f"GLEIF {key}: {p.get('name')}",
        }):
            queued += 1
    return {"queued": queued, "matched_by": ident.get("matched_by"),
            "record_url": ident.get("record_url")}
