"""Async orchestrator του έξυπνου γράφου — η ΜΙΑ πηγή αλήθειας.

Καλείται από: scripts/build_market_graph.py (CLI) + scheduler job
(εβδομαδιαίο refresh). Pipelines + assembly + ranks εδώ· η καθαρή λογική
στα companies.py/ranks.py/quality.py.

Παράγει/ενημερώνει (ΜΟΝΟ additive):
- market_companies (εταιρείες, decayed_eur, n_suspect, pagerank)
- market_graph_edges (AWARDED_TO + PARTNERED_WITH + CO_BID_WITH)
"""
from __future__ import annotations

import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from backend.core.market_graph.companies import (
    AMENDMENT_TITLE_RX,
    RELATION_CO_BID_WITH,
    RELATION_PARTNERED_WITH,
    assemble_company_docs,
    assemble_edge_docs,
    assemble_pair_edges,
    clean_name,
    value_eur,
    growth_pct,
    normalize_vat,
)
from backend.core.market_graph.quality import EUR_SANE_MAX
from backend.core.market_graph.ranks import decay_weight, edge_weight, pagerank
from backend.core.semantic.canonical import canonical_key, is_generic_org
from backend.db.mongo import get_db

BATCH = 1000


def _eur_expr() -> dict:
    """tcv sane ? tcv : (budget sane ? budget : 0) — ΙΔΙΑ λογική με value_eur().

    + AMENDMENT GUARD: τροποποιήσεις/εκτελεστικές/παρατάσεις = €0 (το
    ΠΛΗΡΕΣ ποσό επαναλαμβάνεται ως νέο ADAM → διπλομέτρημα! live: ΟΤΕ
    «Έξυπνα Δίκτυα» 102,7 εκ. ×6 = +616 εκ. φάντασμα).
    """
    tcv = {"$ifNull": ["$total_cost_without_vat", 0]}
    budget = {"$ifNull": ["$contract_budget", 0]}
    cap = EUR_SANE_MAX
    sane = {"$cond": [
        {"$and": [{"$gt": [tcv, 0]}, {"$lte": [tcv, cap]}]},
        "$total_cost_without_vat",
        {"$cond": [
            {"$and": [{"$gt": [budget, 0]}, {"$lte": [budget, cap]}]},
            "$contract_budget", 0]},
    ]}
    return {"$cond": [
        {"$regexMatch": {
            "input": {"$ifNull": ["$title", ""]},
            "regex": AMENDMENT_TITLE_RX, "options": "i"}},
        0, sane]}


def _decay_expr(now: datetime) -> dict:
    """$switch ηλικίας → βάρος — ΣΥΜΒΑΤΟ με ranks.decay_weight (730/1826/3653)."""
    age_days = {"$divide": [{"$subtract": [now, "$contract_signed_date"]},
                            86400000.0]}
    return {"$switch": {
        "branches": [
            {"case": {"$lte": [age_days, 730.0]}, "then": 1.0},
            {"case": {"$lte": [age_days, 1826.0]}, "then": 0.5},
            {"case": {"$lte": [age_days, 3653.0]}, "then": 0.25},
        ],
        "default": 0.1,
    }}


def pairs_pipeline(now: datetime) -> list[dict]:
    return [
        {"$match": {"contractors.0": {"$exists": True},
                    "organization_name": {"$nin": [None, ""]}}},
        {"$unwind": "$contractors"},
        {"$match": {"contractors.vat_number": {"$nin": [None, ""]}}},
        {"$group": {
            "_id": {"vat": "$contractors.vat_number",
                    "org": "$organization_name"},
            "n": {"$sum": 1},
            "eur": {"$sum": _eur_expr()},
            "decayed_eur": {"$sum": {"$multiply": [_eur_expr(),
                                                   _decay_expr(now)]}},
            "n_suspect": {"$sum": {"$cond": [
                {"$gt": [{"$ifNull": ["$total_cost_without_vat", 0]},
                         EUR_SANE_MAX]}, 1, 0]}},
            "first": {"$min": "$contract_signed_date"},
            "last": {"$max": "$contract_signed_date"},
            "sample": {"$first": "$adam"},
        }},
    ]


VARIANTS_PIPELINE: list[dict] = [
    {"$match": {"contractors.0": {"$exists": True}}},
    {"$unwind": "$contractors"},
    {"$match": {"contractors.vat_number": {"$nin": [None, ""]},
                "contractors.name": {"$nin": [None, ""]}}},
    {"$group": {"_id": {"vat": "$contractors.vat_number",
                        "name": "$contractors.name"},
                "n": {"$sum": 1}}},
]

JOINT_PIPELINE: list[dict] = [
    {"$match": {"contractors.1": {"$exists": True}}},
    {"$project": {"adam": 1, "contract_signed_date": 1,
                  "eur": _eur_expr(),
                  "vats": "$contractors.vat_number"}},
]


def growth_pipeline(now: datetime) -> list[dict]:
    """Ανάπτυξη: ευρώ τελευταίου 24μήνου vs προηγούμενου 24μήνου (Target Radar)."""
    cur_start = now - timedelta(days=730)
    prev_start = now - timedelta(days=1460)
    return [
        {"$match": {"contractors.0": {"$exists": True},
                    "contract_signed_date": {"$ne": None}}},
        {"$unwind": "$contractors"},
        {"$match": {"contractors.vat_number": {"$nin": [None, ""]}}},
        {"$group": {
            "_id": "$contractors.vat_number",
            "eur_24m": {"$sum": {"$cond": [
                {"$gte": ["$contract_signed_date", cur_start]},
                _eur_expr(), 0]}},
            "eur_prev24m": {"$sum": {"$cond": [
                {"$and": [
                    {"$gte": ["$contract_signed_date", prev_start]},
                    {"$lt": ["$contract_signed_date", cur_start]}]},
                _eur_expr(), 0]}},
        }},
    ]


SECTORS_PIPELINE: list[dict] = [
    {"$match": {"contractors.0": {"$exists": True},
                "objects.0.cpvs.0": {"$exists": True}}},
    {"$unwind": "$contractors"},
    {"$match": {"contractors.vat_number": {"$nin": [None, ""]}}},
    {"$unwind": "$objects"},
    {"$unwind": "$objects.cpvs"},
    {"$project": {"vat": "$contractors.vat_number",
                  "cpv2": {"$substrCP": ["$objects.cpvs", 0, 2]}}},
    {"$group": {"_id": {"v": "$vat", "c": "$cpv2"}, "n": {"$sum": 1}}},
]


async def _collect_growth(db: Any, now: datetime) -> dict[str, tuple[float, float]]:
    out: dict[str, tuple[float, float]] = {}
    async for r in db.kimdis_contracts.aggregate(growth_pipeline(now),
                                                 allowDiskUse=True):
        vat = normalize_vat(r.get("_id"))
        if vat:
            out[vat] = (float(r.get("eur_24m") or 0.0),
                        float(r.get("eur_prev24m") or 0.0))
    return out


async def _collect_sectors(db: Any) -> dict[str, tuple[str, int]]:
    """vat → (top cpv2, πόσες συμβάσεις) — κυρίαρχος τομέας."""
    best: dict[str, tuple[str, int]] = {}
    async for r in db.kimdis_contracts.aggregate(list(SECTORS_PIPELINE),
                                                 allowDiskUse=True):
        vat = normalize_vat((r.get("_id") or {}).get("v"))
        cpv2 = str((r.get("_id") or {}).get("c") or "").strip()
        n = int(r.get("n") or 0)
        if not vat or len(cpv2) != 2 or not cpv2.isdigit():
            continue
        prev = best.get(vat)
        if prev is None or n > prev[1]:
            best[vat] = (cpv2, n)
    return best


def org_key_fn(text: str) -> str | None:
    """canonical key φορέα — None αν γενικό/άκυρο (χωρίς mega-nodes!)."""
    key = canonical_key("organization", text)
    if not key or len(key) < 4 or is_generic_org(key):
        return None
    return key


async def _load_registry(db: Any) -> dict[str, str]:
    cur = db["entity_registry"].find(
        {"_id": {"$ne": "meta"}}, {"key": 1, "name": 1, "_id": 0})
    return {d["key"]: d["name"] async for d in cur}


async def _collect_pairs(db: Any, now: datetime, limit: int = 0) -> list[dict]:
    pipeline = pairs_pipeline(now)
    if limit:
        pipeline.append({"$limit": limit})
    rows: list[dict] = []
    async for r in db.kimdis_contracts.aggregate(pipeline, allowDiskUse=True):
        rows.append({
            "vat": r["_id"].get("vat"), "org": r["_id"].get("org"),
            "n": r.get("n") or 0, "eur": r.get("eur") or 0.0,
            "decayed_eur": r.get("decayed_eur") or 0.0,
            "n_suspect": r.get("n_suspect") or 0,
            "first": r.get("first"), "last": r.get("last"),
            "sample": r.get("sample"),
        })
    return rows


async def _collect_variants(db: Any, limit: int = 0) -> dict[str, list[tuple[str, int]]]:
    pipeline = list(VARIANTS_PIPELINE)
    if limit:
        pipeline.append({"$limit": limit})
    out: dict[str, list[tuple[str, int]]] = defaultdict(list)
    async for r in db.kimdis_contracts.aggregate(pipeline, allowDiskUse=True):
        vat = normalize_vat(r["_id"].get("vat"))
        name = r["_id"].get("name")
        if vat and name:
            out[vat].append((name, int(r.get("n") or 0)))
    return dict(out)


def _acc_pair(agg: dict, a: str, b: str, *, eur: float = 0.0,
              decayed: float = 0.0, dt: datetime | None = None,
              sample: str | None = None) -> None:
    if a > b:
        a, b = b, a
    acc = agg.setdefault((a, b), {
        "n": 0, "eur": 0.0, "decayed_eur": 0.0,
        "first": None, "last": None, "sample": None,
    })
    acc["n"] += 1
    acc["eur"] += float(eur or 0.0)
    acc["decayed_eur"] += float(decayed or 0.0)
    if isinstance(dt, datetime):
        naive = dt.replace(tzinfo=None) if dt.tzinfo else dt
        if acc["first"] is None or naive < acc["first"]:
            acc["first"] = naive
        if acc["last"] is None or naive > acc["last"]:
            acc["last"] = naive
    if sample and not acc["sample"]:
        acc["sample"] = str(sample)


async def _collect_joint_pairs(db: Any, now: datetime,
                               limit: int = 0) -> dict:
    pipeline = list(JOINT_PIPELINE)
    if limit:
        pipeline.append({"$limit": limit})
    agg: dict = {}
    async for r in db.kimdis_contracts.aggregate(pipeline, allowDiskUse=True):
        vats = sorted({
            normalize_vat(v) for v in (r.get("vats") or [])
            if normalize_vat(v) and len(normalize_vat(v)) >= 5
        })
        if len(vats) < 2:
            continue
        eur = float(r.get("eur") or 0.0)
        dt = r.get("contract_signed_date")
        age_days = None
        if isinstance(dt, datetime):
            aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
            age_days = (now - aware).total_seconds() / 86400.0
        decay = decay_weight(age_days)
        for i in range(len(vats)):
            for j in range(i + 1, len(vats)):
                _acc_pair(agg, vats[i], vats[j], eur=eur,
                          decayed=eur * decay, dt=dt,
                          sample=str(r.get("adam") or ""))
    return agg


async def _collect_cobid_pairs(db: Any) -> tuple[dict, dict[str, str]]:
    by_tender: dict[tuple, set[str]] = defaultdict(set)
    names: dict[str, str] = {}
    cur = db.tender_participants.find(
        {}, {"tender_source": 1, "source_id": 1, "vat": 1, "name": 1, "_id": 0})
    async for r in cur:
        vat = normalize_vat(r.get("vat"))
        if not vat or len(vat) < 5:
            continue
        by_tender[(r.get("tender_source"), r.get("source_id"))].add(vat)
        if r.get("name"):
            names.setdefault(vat, str(r["name"])[:160])
    agg: dict = {}
    for vats in by_tender.values():
        v = sorted(vats)
        for i in range(len(v)):
            for j in range(i + 1, len(v)):
                _acc_pair(agg, v[i], v[j])
    return agg, names


async def _collect_award_companies(db: Any) -> dict[str, dict[str, Any]]:
    """Αναθέσεις Διαύγειας → εταιρείες (για enrichment του γράφου).

    Επιστρέφει {vat: {name, n_awards, awards_eur, first_at, last_at}}.
    ΜΟΝΟ εταιρείες — κανένα edge/ποσό δεν μπαίνει στα ΚΗΜΔΗΣ totals
    (αποφυγή διπλομέτρησης: ΚΗΜΔΗΣ = headline, Διαύγεια = δευτερεύουσα).
    """
    agg: dict[str, dict[str, Any]] = {}
    cur = db.awards.find(
        {"contractor_afm": {"$nin": [None, ""]}},
        {"contractor_afm": 1, "contractor_name": 1, "amount_eur": 1,
         "issue_date": 1, "_id": 0})
    async for r in cur:
        vat = normalize_vat(r.get("contractor_afm"))
        if not vat or len(vat) != 9:
            continue
        row = agg.setdefault(vat, {
            "name": "", "n_awards": 0, "awards_eur": 0.0,
            "first_at": None, "last_at": None})
        if not row["name"] and r.get("contractor_name"):
            row["name"] = clean_name(r.get("contractor_name"))[:160]
        row["n_awards"] += 1
        row["awards_eur"] += value_eur({"tcv": r.get("amount_eur")}) or 0.0
        d = r.get("issue_date")
        if isinstance(d, datetime):
            if row["first_at"] is None or d < row["first_at"]:
                row["first_at"] = d
            if row["last_at"] is None or d > row["last_at"]:
                row["last_at"] = d
    return agg


def assemble_award_company_docs(
    agg: dict[str, dict[str, Any]],
    existing_vats: set[str],
    *,
    now: datetime,
) -> list[dict[str, Any]]:
    """Pure: νέα nodes ΜΟΝΟ για vats εκτός γράφου (source diavgeia_awards)."""
    docs: list[dict[str, Any]] = []
    for vat, row in agg.items():
        if vat in existing_vats or not row.get("name"):
            continue
        docs.append({
            "vat": vat,
            "name": row["name"],
            "n_contracts": 0,
            "total_eur": 0.0,
            "decayed_eur": 0.0,
            "n_awards": int(row.get("n_awards") or 0),
            "awards_eur": round(float(row.get("awards_eur") or 0.0), 2),
            "source": "diavgeia_awards",
            "cpv2": None,
            "cpv2_name": None,
            "first_at": row.get("first_at"),
            "last_at": row.get("last_at"),
            "built_at": now,
        })
    return docs

async def _bulk_upsert(col: Any, docs: list[dict], *,
                       key_fields: list[str]) -> int:
    from pymongo import UpdateOne

    written = 0
    for i in range(0, len(docs), BATCH):
        ops = []
        for d in docs[i:i + BATCH]:
            key = {k: d[k] for k in key_fields}
            upd = dict(d)
            upd.pop("built_at", None)
            ops.append(UpdateOne(key, {"$set": upd,
                                       "$setOnInsert": {"built_at": d.get("built_at")}},
                                 upsert=True))
        res = await col.bulk_write(ops, ordered=False)
        written += (res.upserted_count or 0) + (res.modified_count or 0)
    return written


def _pageranks(edge_docs: list[dict]) -> dict[str, float]:
    nodes: set[str] = set()
    edges: list[tuple[str, str, float]] = []
    for d in edge_docs:
        s = ("c:" if d.get("src_kind") == "company" else "a:") + str(d["src_key"])
        t = ("c:" if d.get("dst_kind") == "company" else "a:") + str(d["dst_key"])
        nodes.add(s)
        nodes.add(t)
        edges.append((s, t, edge_weight(d)))
    pr = pagerank(sorted(nodes), edges, symmetric=True)
    return {n[2:]: v for n, v in pr.items() if n.startswith("c:")}


async def refresh_market_graph(
    *, dry_run: bool = False, limit: int = 0,
) -> dict[str, Any]:
    """Πλήρες refresh: pairs + variants + κοινοπραξίες + co-bid + ranks."""
    t0 = time.perf_counter()
    db = get_db()
    now = datetime.now(UTC)

    pairs = await _collect_pairs(db, now, limit)
    logger.info("market graph: {} pair rows", len(pairs))
    variants = await _collect_variants(db, limit)
    registry = await _load_registry(db)

    companies = assemble_company_docs(
        pairs, variants, now=now,
        key_fn=lambda n: canonical_key("organization", n))
    name_by_vat = {c["vat"]: c["name"] for c in companies}

    # Target Radar εμπλουτισμός: ανάπτυξη 24μ + κυρίαρχος τομέας (CPV2)
    growth = await _collect_growth(db, now)
    sectors = await _collect_sectors(db)
    try:
        from backend.core.ai import cpv_names

        await cpv_names.ensure_cpv_cache()

        def _label(c: str):
            # Το division X → 8ψήφιο X000000 (π.χ. 72 → 72000000-0)
            lab = (cpv_names.label_for(str(c) + "000000")
                   or cpv_names.label_for(str(c)) or "")
            return lab[:80] or None

    except Exception:  # noqa: BLE001
        _label = lambda c: None  # noqa: E731
    n_growth = n_sector = 0
    for c in companies:
        g = growth.get(c["vat"])
        if g:
            c["eur_24m"] = round(g[0], 2)
            c["eur_prev24m"] = round(g[1], 2)
            c["growth_pct"] = growth_pct(g[0], g[1])
            n_growth += 1
        s = sectors.get(c["vat"])
        if s:
            c["cpv2"] = s[0]
            c["cpv2_name"] = _label(s[0])
            n_sector += 1
    edges, skipped = assemble_edge_docs(
        pairs, now=now, name_by_vat=name_by_vat,
        org_key_fn=org_key_fn, registry=registry)

    joint = await _collect_joint_pairs(db, now, limit)
    partner_edges = assemble_pair_edges(
        joint, relation=RELATION_PARTNERED_WITH, now=now,
        name_by_vat=name_by_vat, source="kimdis_contracts")

    cobid, cobid_names = await _collect_cobid_pairs(db)
    cobid_edges = assemble_pair_edges(
        cobid, relation=RELATION_CO_BID_WITH, now=now,
        name_by_vat={**cobid_names, **name_by_vat},
        source="tender_participants")

    # 🧩 DATA MOAT: νέες εταιρείες από Διαύγεια awards (εκτός γράφου ΚΗΜΔΗΣ)
    award_agg = await _collect_award_companies(db)
    award_docs = assemble_award_company_docs(
        award_agg, set(name_by_vat), now=now)

    n_pairs = sum(int(p.get("n") or 0) for p in pairs)
    n_companies = sum(c["n_contracts"] for c in companies)
    n_edges = sum(e["n_contracts"] for e in edges)
    n_skipped = sum(int(p.get("n") or 0) for p in pairs
                    if org_key_fn(str(p.get("org") or "")) is None)
    if n_companies != n_pairs or n_edges + n_skipped != n_pairs:
        raise ValueError(
            f"graph integrity failed: pairs={n_pairs} companies={n_companies} "
            f"edges={n_edges} skipped={n_skipped}")

    ranks = _pageranks(edges + partner_edges + cobid_edges)

    stats: dict[str, Any] = {
        "companies": len(companies),
        "awards_new_companies": len(award_docs),
        "edges": len(edges),
        "partner_edges": len(partner_edges),
        "cobid_edges": len(cobid_edges),
        "ranks_companies": len(ranks),
        "contracts_pairs": n_pairs,
        "skipped_generic": n_skipped,
        "dry_run": bool(dry_run),
        "duration_sec": round(time.perf_counter() - t0, 1),
    }
    if dry_run:
        return stats

    await _bulk_upsert(db.market_companies, companies, key_fields=["vat"])
    if award_docs:
        from pymongo import UpdateOne as _UO

        aops = [_UO({"vat": d["vat"]}, {"$setOnInsert": d}, upsert=True)
                for d in award_docs]
        for i in range(0, len(aops), BATCH):
            await db.market_companies.bulk_write(
                aops[i:i + BATCH], ordered=False)
    await _bulk_upsert(db.market_graph_edges, edges,
                       key_fields=["src_key", "dst_key", "relation"])
    await _bulk_upsert(db.market_graph_edges, partner_edges + cobid_edges,
                       key_fields=["src_key", "dst_key", "relation"])

    from pymongo import UpdateOne

    ops = []
    for vat, val in ranks.items():
        ops.append(UpdateOne({"vat": vat},
                             {"$set": {"pagerank": round(val, 9),
                                       "ranks_built_at": now}}))
        if len(ops) >= BATCH:
            await db.market_companies.bulk_write(ops, ordered=False)
            ops = []
    if ops:
        await db.market_companies.bulk_write(ops, ordered=False)

    logger.info("market graph refreshed: {}", stats)
    return stats


__all__ = ["org_key_fn", "refresh_market_graph"]
