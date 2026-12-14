"""Idempotent builder for the unified graph edge ledger."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from pymongo import ReplaceOne

from backend.core.graph.adapters import (
    from_chain,
    from_contract,
    from_dark,
    from_group,
    from_invest_signal,
    from_market,
    from_project,
    from_semantic,
    from_tender,
)
from backend.core.graph.schema import EDGE_COLLECTION, company_node

SOURCE_VERSIONS = {
    "chain": "chain_edges",
    "contracts": "kimdis_contracts",
    "market": "market_graph_edges",
    "tender": "tender_graph_edges",
    "semantic": "market_edges",
    "group": "group_entities",
    "dark": "dark_signals_raw",
    "invest_signals": "invest_signals",
    "projects": "projects",
}

DEFAULT_SOURCES = tuple(SOURCE_VERSIONS)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _chain(db: Any, limit: int) -> list[dict[str, Any]]:
    award_dates: dict[str, Any] = {}
    async for a in db["tender_awards"].find(
            {"award_ada": {"$exists": True}, "award_date": {"$ne": None}},
            {"award_ada": 1, "award_date": 1}):
        award_dates[str(a.get("award_ada") or "")] = a.get("award_date")
    q = db["chain_edges"].find({}).limit(limit) if limit else db["chain_edges"].find({})
    out = []
    async for doc in q:
        edge = from_chain(doc, award_dates)
        if edge:
            out.append(edge)
    return out


async def build_contract_quarantine(db: Any, *, limit: int = 0) -> dict[str, Any]:
    q = db["kimdis_contracts"].find(
        {"contractors.0": {"$exists": True}},
        {"adam": 1, "organization_name": 1, "contractors": 1})
    if limit:
        q = q.limit(limit)
    inserted = 0
    checked = 0
    async for doc in q:
        checked += 1
        for contractor in doc.get("contractors") or []:
            if not isinstance(contractor, dict):
                continue
            raw_vat = str(contractor.get("vat_number") or "").strip()
            if company_node(raw_vat):
                continue
            name = str(contractor.get("name") or "").strip()
            key = hashlib.sha256(
                f"kimdis_contracts|{doc.get('adam')}|{raw_vat}|{name}".encode()
            ).hexdigest()
            await db["graph_edge_quarantine"].replace_one(
                {"_id": key},
                {"_id": key, "source": "kimdis_contracts",
                 "source_id": doc.get("adam"),
                 "organization_name": doc.get("organization_name"),
                 "raw_vat": raw_vat, "contractor_name": name,
                 "reason": "invalid_vat",
                 "created_at": _now()},
                upsert=True)
            inserted += 1
    return {"contracts_checked": checked, "invalid_rows": inserted}


async def _contracts(db: Any, limit: int) -> list[dict[str, Any]]:
    q = db["kimdis_contracts"].find({}).limit(limit) if limit else db["kimdis_contracts"].find({})
    out = []
    async for doc in q:
        out.extend(from_contract(doc))
    return out


async def _market(db: Any, limit: int) -> list[dict[str, Any]]:
    q = db["market_graph_edges"].find({}).limit(limit) if limit else db["market_graph_edges"].find({})
    out = []
    async for doc in q:
        edge = from_market(doc)
        if edge:
            out.append(edge)
    return out


async def _tender(db: Any, limit: int) -> list[dict[str, Any]]:
    dates: dict[str, Any] = {}
    async for t in db["tenders"].find(
            {"status": "active", "source_id": {"$exists": True}},
            {"source": 1, "source_id": 1, "published_at": 1, "created_at": 1}):
        key = f"{t.get('source')}:{t.get('source_id')}"
        dates[key] = t.get("published_at") or t.get("created_at")
    q = db["tender_graph_edges"].find({}).limit(limit) if limit else db["tender_graph_edges"].find({})
    out = []
    async for doc in q:
        edge = from_tender(doc, dates)
        if edge:
            out.append(edge)
    return out


async def _semantic(db: Any, limit: int) -> list[dict[str, Any]]:
    q = db["market_edges"].find({}).limit(limit) if limit else db["market_edges"].find({})
    out = []
    async for doc in q:
        edge = from_semantic(doc)
        if edge:
            out.append(edge)
    return out


async def _group(db: Any, limit: int) -> list[dict[str, Any]]:
    q = db["group_entities"].find({}).limit(limit) if limit else db["group_entities"].find({})
    rows = [doc async for doc in q]
    by_key = {(str(d.get("org_id")), str(d.get("key"))): d for d in rows}
    out = []
    for doc in rows:
        parent = by_key.get((str(doc.get("org_id")), str(doc.get("parent_key"))))
        edge = from_group(doc, parent)
        if edge:
            out.append(edge)
    return out


async def _dark(db: Any, limit: int) -> list[dict[str, Any]]:
    q = db["dark_signals_raw"].find(
        {"linked_entities.0": {"$exists": True}})
    if limit:
        q = q.limit(limit)
    out = []
    async for doc in q:
        out.extend(from_dark(doc))
    return out


async def _invest(db: Any, limit: int) -> list[dict[str, Any]]:
    q = db["invest_signals"].find({
        "linked_to_project": {"$exists": True, "$ne": "QUEUE"}})
    if limit:
        q = q.limit(limit)
    out = []
    async for doc in q:
        edge = from_invest_signal(doc)
        if edge:
            out.append(edge)
    return out


async def _projects(db: Any, limit: int) -> list[dict[str, Any]]:
    q = db["projects"].find({"stage_history.0": {"$exists": True}})
    if limit:
        q = q.limit(limit)
    out = []
    async for doc in q:
        out.extend(from_project(doc))
    return out


READERS = {
    "chain": _chain,
    "contracts": _contracts,
    "market": _market,
    "tender": _tender,
    "semantic": _semantic,
    "group": _group,
    "dark": _dark,
    "invest_signals": _invest,
    "projects": _projects,
}


async def build_unified_graph(
    db: Any = None,
    *,
    sources: list[str] | tuple[str, ...] | None = None,
    limit: int = 0,
    rebuild: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    if db is None:
        from backend.db.mongo import get_db

        db = get_db()
    selected = tuple(sources or DEFAULT_SOURCES)
    unknown = [s for s in selected if s not in READERS]
    if unknown:
        raise ValueError(f"unknown graph sources: {unknown}")
    build_id = _now().strftime("unified-%Y%m%dT%H%M%SZ")
    if rebuild and not dry_run:
        versions = [SOURCE_VERSIONS[s] for s in selected]
        await db[EDGE_COLLECTION].delete_many(
            {"dataset_version": {"$in": versions}})
    stats: dict[str, Any] = {
        "build_id": build_id, "dry_run": bool(dry_run), "sources": {},
    }
    total = 0
    for name in selected:
        edges = await READERS[name](db, max(0, int(limit)))
        seen: set[str] = set()
        unique = []
        for edge in edges:
            key = edge.get("edge_key")
            if key and key not in seen:
                seen.add(key)
                unique.append(edge)
        stats["sources"][name] = {
            "edges": len(unique),
            "sample": unique[:2] if dry_run else None,
        }
        total += len(unique)
        if dry_run or not unique:
            continue
        matched = 0
        upserted = 0
        modified = 0
        for i in range(0, len(unique), 1000):
            ops = [ReplaceOne({"edge_key": e["edge_key"]}, e, upsert=True)
                   for e in unique[i:i + 1000]]
            res = await db[EDGE_COLLECTION].bulk_write(ops, ordered=False)
            matched += int(res.matched_count)
            upserted += int(res.upserted_count)
            modified += int(res.modified_count)
        stats["sources"][name].update({
            "matched": matched, "upserted": upserted, "modified": modified,
        })
        logger.info("unified graph {}: {} edges", name, len(unique))
    stats["total_edges"] = total
    stats["written"] = not dry_run
    if "contracts" in selected and not dry_run:
        stats["quarantine"] = await build_contract_quarantine(db, limit=limit)
    if not dry_run:
        stats["quality"] = await graph_quality(db, refresh=True)
    return stats


async def graph_quality(db: Any, *, org_id: Any = None,
                        refresh: bool = False) -> dict[str, Any]:
    from backend.core.graph.query import tenant_filter

    if org_id is None and not refresh:
        cached = await db["graph_stats"].find_one({"_id": "public"})
        if cached:
            return {k: v for k, v in cached.items() if k != "_id"}
    match = tenant_filter(org_id)
    total = await db[EDGE_COLLECTION].count_documents(match)
    by_domain: dict[str, int] = {}
    by_tier: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_temporal: dict[str, int] = {}
    by_granularity: dict[str, int] = {}
    for field, target in (("domain", by_domain), ("source_tier", by_tier),
                          ("status", by_status),
                          ("temporal_quality", by_temporal),
                          ("granularity", by_granularity)):
        async for row in db[EDGE_COLLECTION].aggregate([
            {"$match": match},
            {"$group": {"_id": f"${field}", "n": {"$sum": 1}}},
        ]):
            target[str(row["_id"])] = int(row["n"])
    missing_endpoint = await db[EDGE_COLLECTION].count_documents({
        **match,
        "$or": [{"src_type": None}, {"dst_type": None}],
    })
    result = {
        "total": total,
        "by_domain": by_domain,
        "by_tier": by_tier,
        "by_status": by_status,
        "by_temporal_quality": by_temporal,
        "by_granularity": by_granularity,
        "missing_endpoint": missing_endpoint,
        "org_id": str(org_id) if org_id is not None else None,
    }
    if org_id is None:
        await db["graph_stats"].replace_one(
            {"_id": "public"},
            {"_id": "public", **result, "updated_at": _now()}, upsert=True)
    return result
