"""CPV-aware demand-side graph — tenders ↔ CPV ↔ companies.

Νέο collection `tender_graph_edges` (δεν αγγίζει το supply-side
`market_graph_edges`):

- `TENDER_CPV`:        tender → CPV division (2ψήφιο)
- `COMPANY_CPV`:       company (ΑΦΜ) → CPV division (από ΟΛΕΣ τις συμβάσεις)
- `TENDER_SIMILAR_TO`: tender ↔ tender (ίδια division, score κατά βάθος CPV)

Deterministic, χωρίς LLM. Το AI gate παραμένει το τελικό φίλτρο στο
matching· ο γράφος δίνει ανάκληση/context («συνδεδεμένοι διαγωνισμοί»,
«εταιρείες με ιστορικό στο CPV»).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from pymongo import UpdateOne

from backend.db.mongo import get_db

COLLECTION = "tender_graph_edges"
MAX_SIMILAR_PER_TENDER = 10
_EXCLUDED_SOURCES = ("isupplies",)
_MAX_TENDERS = 8_000
_BATCH = 1000

_DEPTH_SCORE = {8: 1.0, 7: 0.9, 6: 0.8, 5: 0.7, 4: 0.6, 3: 0.5,
                2: 0.4}


def _digits(code: Any) -> str:
    return "".join(ch for ch in str(code or "") if ch.isdigit())


def cpv_divisions(codes: list[str] | None) -> set[str]:
    out: set[str] = set()
    for code in codes or []:
        digits = _digits(code)
        if len(digits) >= 2:
            out.add(digits[:2])
    return out


def _shared_depth(a: list[str] | None, b: list[str] | None) -> int:
    """Βαθύτερο κοινό ψηφιακό prefix (8/6/4/2) — hierarchical CPV."""
    best = 0
    for ca in a or []:
        da = _digits(ca)
        for cb in b or []:
            db = _digits(cb)
            depth = 0
            for x, y in zip(da, db, strict=False):
                if x != y:
                    break
                depth += 1
            if depth > best:
                best = depth
    return best


def build_similar_pairs(tenders: list[dict[str, Any]],
                        *, max_per_tender: int = MAX_SIMILAR_PER_TENDER,
                        now: datetime | None = None
                        ) -> list[dict[str, Any]]:
    """Pure: ομαδοποίηση ανά DIVISION (2ψήφιο), top-K κατά βάθος CPV."""
    now = now or datetime.now(timezone.utc)
    by_div: dict[str, list[dict[str, Any]]] = {}
    for t in tenders:
        for div in cpv_divisions(t.get("cpv_codes")):
            by_div.setdefault(div, []).append(t)
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def _key(t: dict[str, Any]) -> str:
        return f"{t.get('source')}:{t.get('source_id')}"

    for div, group in by_div.items():
        if len(group) < 2:
            continue
        for src in group:
            candidates = []
            for dst in group:
                if dst is src:
                    continue
                depth = _shared_depth(src.get("cpv_codes"),
                                      dst.get("cpv_codes"))
                if depth < 2:
                    continue
                candidates.append((_DEPTH_SCORE.get(depth, 0.2), dst, depth))
            candidates.sort(key=lambda x: -x[0])
            for score, dst, depth in candidates[:max_per_tender]:
                pair = (_key(src), _key(dst), div)
                if pair in seen:
                    continue
                seen.add(pair)
                edges.append({
                    "src_key": pair[0], "src_kind": "tender",
                    "src_label": (src.get("title") or "")[:160],
                    "dst_key": pair[1], "dst_kind": "tender",
                    "dst_label": (dst.get("title") or "")[:160],
                    "relation": "TENDER_SIMILAR_TO",
                    "cpv_division": div,
                    "shared_depth": depth,
                    "score": score,
                    "source": "tender_graph",
                })
    return edges


async def _company_cpv_rows(db: Any) -> list[dict[str, Any]]:
    """ΑΦΜ → division (n συμβάσεις, αξία) από ΟΛΕΣ τις συμβάσεις."""
    pipeline = [
        {"$unwind": "$objects"},
        {"$unwind": "$objects.cpvs"},
        {"$addFields": {"div": {"$substrCP": ["$objects.cpvs", 0, 2]}}},
        {"$unwind": "$contractors"},
        {"$group": {
            "_id": {"v": "$contractors.vat_number", "d": "$div"},
            "name": {"$last": "$contractors.name"},
            "n": {"$sum": 1},
            "eur": {"$sum": {"$ifNull": [
                "$objects.cost_without_vat", 0]}},
        }},
        {"$match": {"_id.v": {"$nin": [None, ""]}}},
    ]
    return await db["kimdis_contracts"].aggregate(
        pipeline, allowDiskUse=True).to_list(500_000)


def assemble_edges(tenders: list[dict[str, Any]],
                   company_rows: list[dict[str, Any]],
                   *, now: datetime | None = None) -> dict[str, Any]:
    """Pure: tender→CPV, company→CPV, tender↔tender edges."""
    now = now or datetime.now(timezone.utc)
    edges: list[dict[str, Any]] = []
    for t in tenders:
        key = f"{t.get('source')}:{t.get('source_id')}"
        for div in cpv_divisions(t.get("cpv_codes")):
            edges.append({
                "src_key": key, "src_kind": "tender",
                "src_label": (t.get("title") or "")[:160],
                "dst_key": div, "dst_kind": "cpv",
                "dst_label": div,
                "relation": "TENDER_CPV",
                "source": "tender_graph",
            })
    for row in company_rows:
        ident = row.get("_id") or {}
        vat = str(ident.get("v") or "")
        div = str(ident.get("d") or "")
        if not vat or len(div) != 2:
            continue
        edges.append({
            "src_key": vat, "src_kind": "company",
            "src_label": (row.get("name") or vat)[:160],
            "dst_key": div, "dst_kind": "cpv",
            "dst_label": div,
            "relation": "COMPANY_CPV",
            "n_contracts": int(row.get("n") or 0),
            "total_eur": round(float(row.get("eur") or 0), 2),
            "source": "tender_graph",
        })
    edges.extend(build_similar_pairs(tenders, now=now))
    return {"edges": edges, "tenders": len(tenders),
            "company_rows": len(company_rows),
            "similar_edges": sum(1 for e in edges
                                 if e["relation"] == "TENDER_SIMILAR_TO")}


async def refresh_tender_graph(dry_run: bool = False) -> dict[str, Any]:
    t0 = time.perf_counter()
    db = get_db()
    now = datetime.now(timezone.utc)
    tenders = await db["tenders"].find(
        {"status": "active", "deadline": {"$gte": now},
         "duplicate_of": {"$exists": False},
         "source": {"$nin": list(_EXCLUDED_SOURCES)},
         "cpv_codes": {"$exists": True, "$ne": []}},
        {"_id": 0, "source": 1, "source_id": 1, "title": 1,
         "cpv_codes": 1, "deadline": 1, "authority_name": 1},
    ).limit(_MAX_TENDERS).to_list(_MAX_TENDERS)
    company_rows = await _company_cpv_rows(db)
    built = assemble_edges(tenders, company_rows, now=now)
    edges = built["edges"]
    stats = {
        "tenders": built["tenders"],
        "company_rows": built["company_rows"],
        "edges": len(edges),
        "similar_edges": built["similar_edges"],
        "duration_sec": round(time.perf_counter() - t0, 1),
        "dry_run": dry_run,
    }
    if dry_run:
        return stats

    # Καθαρισμός παλιών tender-graph edges (idempotent rebuild).
    try:
        await db[COLLECTION].delete_many({"source": "tender_graph"})
    except Exception as exc:  # noqa: BLE001
        logger.warning("tender_graph: cleanup failed: {}", exc)

    docs = [{**e, "built_at": now} for e in edges]
    for i in range(0, len(docs), 5000):
        await db[COLLECTION].insert_many(
            docs[i:i + 5000], ordered=False)
    try:
        await db[COLLECTION].create_index(
            [("src_key", 1), ("relation", 1)])
        await db[COLLECTION].create_index(
            [("dst_key", 1), ("relation", 1)])
        await db[COLLECTION].create_index(
            [("relation", 1), ("dst_key", 1), ("n_contracts", -1)])
    except Exception:  # noqa: BLE001
        pass
    stats["duration_sec"] = round(time.perf_counter() - t0, 1)
    logger.info("tender graph refreshed: {}", stats)
    return stats
