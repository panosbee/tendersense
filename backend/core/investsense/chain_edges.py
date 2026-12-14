"""Materialized, immutable/bitemporal ``chain_edges`` builder.

Step 1 of the graph architecture: derive edges with the existing exact-identifier
resolver and persist them additively. No source collection is modified. The
builder is idempotent and can be rolled back by dropping ``chain_edges``.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger
from pymongo.errors import DuplicateKeyError

from backend.core.investsense.chain import build_tender_chain

CHAIN_EDGES = "chain_edges"
STATE = "chain_build_state"
STATE_ID = "tender_edges"
HISTORICAL_STATE_ID = "tender_edges_historical"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _event_time(src: dict[str, Any], dst: dict[str, Any],
                relation: str, chain: dict[str, Any]) -> datetime:
    if relation in {"AWARDED_AS", "AWARDED_TO"}:
        return _parse_dt(dst.get("date")) or _parse_dt(src.get("created_at")) or _now()
    if relation in {"FORMALIZED_BY", "SUPPLIED_BY"}:
        return _parse_dt(dst.get("signed_at")) or _now()
    if relation == "PAID_BY":
        return _parse_dt(dst.get("last_at")) or _now()
    if relation == "ASSESSED_IN":
        return _parse_dt(dst.get("created_at")) or _now()
    return (_parse_dt(src.get("published_at"))
            or _parse_dt(src.get("created_at"))
            or _now())


def _content_hash(doc: dict[str, Any]) -> str:
    payload = {
        "src": doc.get("src"),
        "dst": doc.get("dst"),
        "relation": doc.get("relation"),
        "source": doc.get("source"),
        "source_id": doc.get("source_id"),
        "source_url": doc.get("source_url"),
        "evidence_quote": doc.get("evidence_quote"),
        "confidence": doc.get("confidence"),
        "pct": doc.get("pct"),
        "role": doc.get("role"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                     default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _identity(doc: dict[str, Any]) -> str:
    payload = [doc.get("src", {}).get("id"), doc.get("dst", {}).get("id"),
               doc.get("relation"), doc.get("source"), doc.get("source_id")]
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()


def edge_docs_from_chain(chain: dict[str, Any]) -> list[dict[str, Any]]:
    """Pure mapping: chain nodes/edges -> immutable edge documents."""
    nodes = {n.get("id"): n for n in (chain.get("nodes") or [])}
    tender_id = str(chain.get("tender_id") or "")
    now = _now()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for e in (chain.get("edges") or []):
        src = nodes.get(e.get("from"))
        dst = nodes.get(e.get("to"))
        if not src or not dst:
            continue
        relation = str(e.get("relation") or "")
        if not relation:
            continue
        source = str(e.get("source") or src.get("source") or "")
        source_id = str(src.get("source_id") or "")
        src_snap = {
            "type": src.get("type"), "id": src.get("id"),
            "label": src.get("label"), "url": src.get("url"),
        }
        dst_snap = {
            "type": dst.get("type"), "id": dst.get("id"),
            "label": dst.get("label"), "url": dst.get("url"),
        }
        valid_from = _event_time(src, dst, relation, chain)
        doc: dict[str, Any] = {
            "tender_id": tender_id,
            "src": src_snap,
            "dst": dst_snap,
            "relation": relation,
            "valid_from": valid_from,
            "valid_to": None,
            "observed_at": now,
            "created_at": now,
            "source": source,
            "source_id": source_id or None,
            "source_url": (dst.get("url") or src.get("url")
                           or dst.get("link") or src.get("link") or None),
            "evidence_quote": str(e.get("evidence") or "") or None,
            "confidence": float(e.get("confidence") or 1.0),
            "pct": e.get("pct"),
            "role": e.get("role"),
            "method": "assessment" if source == "intel_assessments" else "exact",
            "model": None,
            "prompt_version": None,
            "tenant_scope": "public",
            "supersedes": None,
            "superseded_by": None,
            "status": "current",
        }
        doc["content_hash"] = _content_hash(doc)
        doc["identity_key"] = _identity(doc)
        doc["edge_key"] = hashlib.sha256(
            (doc["identity_key"] + doc["content_hash"]
             + valid_from.isoformat()).encode("utf-8")
        ).hexdigest()
        if doc["edge_key"] in seen:
            continue
        seen.add(doc["edge_key"])
        out.append(doc)
    return out


async def persist_edges(db: Any, docs: list[dict[str, Any]]) -> dict[str, int]:
    """Idempotent append. Never overwrites an existing edge in place."""
    inserted = 0
    unchanged = 0
    superseded = 0
    for doc in docs:
        current = await db[CHAIN_EDGES].find_one(
            {"identity_key": doc["identity_key"], "valid_to": None},
            {"edge_key": 1, "content_hash": 1},
        )
        if current:
            if current.get("content_hash") == doc["content_hash"]:
                unchanged += 1
                continue
            # Close the old current edge; keep it immutable in history.
            await db[CHAIN_EDGES].update_one(
                {"edge_key": current["edge_key"], "valid_to": None},
                {"$set": {"valid_to": _now(),
                          "superseded_by": doc["edge_key"],
                          "status": "superseded"}},
            )
            doc["supersedes"] = current["edge_key"]
            superseded += 1
        doc.pop("_id", None)
        try:
            await db[CHAIN_EDGES].insert_one(doc)
            inserted += 1
        except DuplicateKeyError:
            unchanged += 1
    return {"inserted": inserted, "unchanged": unchanged,
            "superseded": superseded, "total": len(docs)}


async def build_for_tender(
    db: Any, tender_id: str, *, dry_run: bool = True,
) -> dict[str, Any]:
    chain = await build_tender_chain(db, tender_id)
    docs = edge_docs_from_chain(chain)
    if dry_run:
        return {"tender_id": str(tender_id), "edges": len(docs),
                "dry_run": True, "preview": docs[:3]}
    res = await persist_edges(db, docs)
    res.update({"tender_id": str(tender_id), "dry_run": False})
    return res


async def build_chain_edges(
    db: Any, *, limit: int = 100, dry_run: bool = True,
    tender_ids: list[str] | None = None, since: datetime | None = None,
    active_only: bool = False,
) -> dict[str, Any]:
    """Bounded incremental builder.

    Without explicit tender IDs, walks tenders by ``updated_at`` from the
    checkpoint. Contract/payment-only changes need their own source watermark;
    this first increment intentionally rebuilds only the tender batch.
    """
    limit = max(1, min(1000, int(limit)))
    q: dict[str, Any] = {}
    if tender_ids:
        q["_id"] = {"$in": [ObjectId(x) for x in tender_ids
                            if ObjectId.is_valid(x)]}
    elif since:
        q["updated_at"] = {"$gte": since}
    else:
        state = await db[STATE].find_one({"_id": STATE_ID}) or {}
        if state.get("last_updated_at"):
            q["updated_at"] = {"$gt": state["last_updated_at"]}
    if active_only:
        q["status"] = "active"
        q["deadline"] = {"$gte": _now()}
    cur = db["tenders"].find(q, {"_id": 1, "updated_at": 1}).sort(
        [("updated_at", 1), ("_id", 1)]).limit(limit)
    rows = [r async for r in cur]
    stats = {"requested": len(rows), "built": 0, "edges": 0,
             "inserted": 0, "unchanged": 0, "superseded": 0,
             "errors": 0, "dry_run": dry_run}
    last_updated = None
    last_id = None
    for row in rows:
        tid = str(row["_id"])
        try:
            res = await build_for_tender(db, tid, dry_run=dry_run)
            stats["built"] += 1
            if dry_run:
                stats["edges"] += int(res.get("edges") or 0)
            else:
                stats["edges"] += int(res.get("inserted", 0)) + int(
                    res.get("unchanged", 0)) + int(res.get("superseded", 0))
                stats["inserted"] += int(res.get("inserted", 0))
                stats["unchanged"] += int(res.get("unchanged", 0))
                stats["superseded"] += int(res.get("superseded", 0))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ChainEdges] {} failed: {}", tid, exc)
            stats["errors"] += 1
        last_updated = row.get("updated_at")
        last_id = tid
    if not dry_run and rows:
        await db[STATE].update_one(
            {"_id": STATE_ID},
            {"$set": {"last_updated_at": last_updated,
                      "last_tender_id": last_id, "last_run_at": _now(),
                      "last_stats": stats}},
            upsert=True,
        )
    return stats


async def build_historical_chain_edges(
    db: Any, *, limit: int = 50, dry_run: bool = True,
) -> dict[str, Any]:
    """Walk all tenders by stable ObjectId cursor, separate from active state."""
    limit = max(1, min(500, int(limit)))
    state = await db[STATE].find_one(
        {"_id": HISTORICAL_STATE_ID}) or {}
    q: dict[str, Any] = {}
    last_id = str(state.get("last_tender_id") or "")
    if ObjectId.is_valid(last_id):
        q["_id"] = {"$gt": ObjectId(last_id)}
    cur = db["tenders"].find(q, {"_id": 1}).sort("_id", 1).limit(limit)
    rows = [r async for r in cur]
    stats: dict[str, Any] = {
        "requested": len(rows), "built": 0, "edges": 0, "inserted": 0,
        "unchanged": 0, "superseded": 0, "errors": 0,
        "dry_run": dry_run, "historical": True,
    }
    last_tid = None
    for row in rows:
        tid = str(row["_id"])
        try:
            res = await build_for_tender(db, tid, dry_run=dry_run)
            stats["built"] += 1
            if dry_run:
                stats["edges"] += int(res.get("edges") or 0)
            else:
                stats["edges"] += int(res.get("inserted", 0)) + int(
                    res.get("unchanged", 0)) + int(res.get("superseded", 0))
                stats["inserted"] += int(res.get("inserted", 0))
                stats["unchanged"] += int(res.get("unchanged", 0))
                stats["superseded"] += int(res.get("superseded", 0))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ChainEdgesHistorical] {} failed: {}", tid, exc)
            stats["errors"] += 1
        last_tid = tid
    if not dry_run and rows:
        await db[STATE].update_one(
            {"_id": HISTORICAL_STATE_ID},
            {"$set": {"last_tender_id": last_tid, "last_run_at": _now(),
                      "last_stats": stats}},
            upsert=True,
        )
    stats["last_tender_id"] = last_tid
    return stats


async def build_materialized_tender_chain(
    db: Any, tender_id: str,
) -> dict[str, Any] | None:
    """Read the current edge snapshot; None means caller must use live chain."""
    tid = str(tender_id or "").strip()
    if not ObjectId.is_valid(tid):
        return None
    rows = await db[CHAIN_EDGES].find(
        {"tender_id": tid, "valid_to": None},
        {"src": 1, "dst": 1, "relation": 1, "source": 1, "confidence": 1,
         "evidence_quote": 1, "pct": 1, "role": 1, "source_url": 1},
    ).sort("valid_from", 1).limit(1000).to_list(1000)
    if not rows:
        return None
    tender = await db["tenders"].find_one(
        {"_id": ObjectId(tid)},
        {"title": 1, "authority_name": 1, "estimated_value_eur": 1,
         "deadline": 1, "source": 1, "source_id": 1},
    )
    if not tender:
        return None
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    seen_steps: set[tuple[str, str, str]] = set()
    for row in rows:
        src = row.get("src") or {}
        dst = row.get("dst") or {}
        for snap in (src, dst):
            nid = str(snap.get("id") or "")
            if not nid:
                continue
            cur = nodes.setdefault(nid, {
                "id": nid, "type": snap.get("type"),
                "label": snap.get("label") or nid,
            })
            if snap.get("url") and not cur.get("url"):
                cur["url"] = snap["url"]
        sid = str(src.get("id") or "")
        did = str(dst.get("id") or "")
        if not sid or not did:
            continue
        relation = str(row.get("relation") or "")
        edges.append({
            "from": sid, "to": did, "relation": relation,
            "source": str(row.get("source") or ""),
            "confidence": float(row.get("confidence") or 1.0),
            "evidence": str(row.get("evidence_quote") or "")[:400],
            "pct": row.get("pct"), "role": row.get("role"),
        })
        key = (str(dst.get("type") or ""), relation,
               str(dst.get("label") or did))
        if key not in seen_steps:
            seen_steps.add(key)
            steps.append({
                "type": str(dst.get("type") or "unknown"),
                "label": str(dst.get("label") or did),
                "relation": relation, "status": "present",
                "meta": {"source": row.get("source"),
                         "pct": row.get("pct"), "role": row.get("role")},
                "url": row.get("source_url") or dst.get("url"),
            })
    tender_node = nodes.get(f"tender:{tid}")
    if tender_node and not tender_node.get("url"):
        tender_node["url"] = None
    has_award = any(e["relation"] == "AWARDED_AS" for e in edges)
    has_company = any(e["relation"] == "AWARDED_TO" for e in edges)
    has_contract = any(e["relation"] == "FORMALIZED_BY" for e in edges)
    has_payments = any(e["relation"] == "PAID_BY" for e in edges)
    return {
        "available": True,
        "storage": "materialized",
        "tender_id": tid,
        "tender": {
            "title": tender.get("title"),
            "authority_name": tender.get("authority_name"),
            "value_eur": tender.get("estimated_value_eur"),
            "deadline": tender.get("deadline").isoformat()
            if isinstance(tender.get("deadline"), datetime) else tender.get("deadline"),
            "source": tender.get("source"),
            "source_id": tender.get("source_id"),
        },
        "nodes": list(nodes.values()),
        "edges": edges,
        "steps": steps,
        "missing": [],
        "summary": {
            "nodes": len(nodes), "edges": len(edges), "steps": len(steps),
            "has_award": has_award, "has_contract": has_contract,
            "has_payments": has_payments, "has_company": has_company,
            "ownership_edges": sum(
                1 for e in edges if e["relation"] in {
                    "SHAREHOLDER_OF", "CONTROLLED_BY", "SUBSIDIARY_OF"}),
            "assessments": sum(1 for n in nodes.values()
                               if n.get("type") == "assessment"),
        },
        "note": "Materialized exact-identifier chain; live fallback when unavailable.",
    }


async def verify_tender(db: Any, tender_id: str) -> dict[str, Any]:
    tid = str(tender_id)
    rows = await db[CHAIN_EDGES].find(
        {"tender_id": tid, "valid_to": None},
        {"relation": 1, "src.type": 1, "dst.type": 1, "source": 1,
         "created_at": 1},
    ).to_list(200)
    return {
        "tender_id": tid,
        "current_edges": len(rows),
        "by_relation": {r: sum(1 for x in rows if x.get("relation") == r)
                        for r in sorted({x.get("relation") for x in rows})},
        "sources": sorted({x.get("source") for x in rows if x.get("source")}),
        "duplicates": len(rows) - len({(x.get("src", {}).get("id"),
                                        x.get("dst", {}).get("id"),
                                        x.get("relation")) for x in rows}),
    }
