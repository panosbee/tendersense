"""Δημόσιος γράφος έργων — API για την οπτικοποίηση δικτύου (/graph).

Nodes: έργα του γράφου (χρώμα = στάδιο, μέγεθος = αξία) + φορείς
(όσοι συμμετέχουν σε ≥2 έργα — αλλιώς χάος).
Edges: project → authority (ντετερμινιστική συμμετοχή στο έργο).
Φίλτρα: στάδιο, φορέας (για authority users: ο δικός τους γράφος).
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from datetime import datetime, timezone
from loguru import logger

from backend.db.mongo import get_db
from backend.deps import current_org
from backend.deps import require_active_license as get_current_user
from backend.deps import require_supplier
from backend.models.user import User

router = APIRouter(prefix="/api/graph", tags=["graph"])


async def _graph_org_id(user: User, org: dict | None) -> Any:
    if org is not None:
        return org.get("_id")
    try:
        from backend.db.repositories import organization_repo

        orgs = await organization_repo.list_orgs_for_user(user.id)
        return orgs[0]["_id"] if orgs else None
    except Exception:  # noqa: BLE001
        return None

STAGE_COLORS = {
    "funding_call": "#dc2626",
    "included": "#f59e0b",
    "tendered": "#2563eb",
    "paid": "#059669",
}
DEFAULT_COLOR = "#94a3b8"


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _stage(p: dict[str, Any]) -> str | None:
    stages = [s.get("stage") for s in (p.get("stage_history") or []) if s.get("stage")]
    return stages[-1] if stages else None


def _value(p: dict[str, Any]) -> float | None:
    for c in (p.get("contracts") or []):
        v = c.get("value_eur")
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    return None


@router.get("/events/compare")
async def graph_events_compare(
    limit: int = Query(default=100, ge=10, le=500),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """DoD Ε2: replay vs rebuild — πόσο συμφωνούν (read-only)."""
    from backend.core.agent.event_ledger import compare_replay_vs_rebuild

    return await compare_replay_vs_rebuild(limit=limit)


@router.get("/events/{project_key}")
async def graph_project_timeline(
    project_key: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Το χρονολόγιο ΕΝΟΣ έργου από τα events (replay όψη, read-only)."""
    from backend.core.agent.event_ledger import replay_timeline

    return {"project_key": project_key, "timeline": await replay_timeline(project_key)}


@router.get("/events")
async def graph_events(
    hours: int = Query(default=24, ge=1, le=720),
    event_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """«Τι άλλαξε στον πυρήνα τις τελευταίες Ν ώρες» — read-only diff
    από το immutable event ledger (Φάση Α, Ε1)."""
    from backend.core.agent.event_ledger import (
        events_since,
        events_since_stats,
        hours_ago,
        ledger_stats,
    )

    since = hours_ago(hours)
    return {
        "since": since.isoformat(),
        "stats": await events_since_stats(since),
        "events": await events_since(since, event_type=event_type, limit=limit),
        "ledger": await ledger_stats(),
    }


# ── 📋 Review Queue (fuzzy contract links — ο ΑΝΘΡΩΠΟΣ κρίνει!) ──────────


@router.get("/review-queue")
async def review_queue(
    status: str = Query(default="pending", max_length=20),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Τα fuzzy links που περιμένουν κρίση (score 0.6-0.75!)."""
    db = get_db()
    docs = await db["project_review_queue"].find(
        {"status": status}).sort("score", -1).limit(limit).to_list(limit)
    items = []
    for d in docs:
        items.append({
            "id": str(d["_id"]),
            "project_key": d.get("project_key"),
            "project_title": d.get("project_title"),
            "contract_adam": d.get("source_id"),
            "doc_title": d.get("doc_title"),
            "score": d.get("score"),
            "status": d.get("status"),
            "at": str(d.get("created_at"))[:19],
        })
    total = await db["project_review_queue"].count_documents({"status": status})
    return {"items": items, "total": total}


@router.post("/review-queue/{item_id}/decide")
async def review_decide(
    item_id: str,
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """✅/❌ ο άνθρωπος κρίνει: accept → το contract πάει στο έργο!"""
    from bson import ObjectId

    db = get_db()
    accept = bool(payload.get("accept"))
    if not ObjectId.is_valid(item_id):
        raise HTTPException(status_code=400, detail="Άκυρο id.")
    q = await db["project_review_queue"].find_one({"_id": ObjectId(item_id)})
    if q is None:
        raise HTTPException(status_code=404, detail="Δεν βρέθηκε.")
    if accept:
        # + το contract στο έργο (link_confidence: ο άνθρωπος = 0.95!)
        k = await db["kimdis_contracts"].find_one(
            {"adam": q.get("source_id")},
            {"adam": 1, "title": 1, "contract_budget": 1,
             "total_cost_without_vat": 1, "contract_signed_date": 1,
             "contractors": 1})
        if k:
            await db["projects"].update_one(
                {"key": q.get("project_key")},
                {"$addToSet": {"contracts": {
                    "adam": k.get("adam"),
                    "title": str(k.get("title") or "")[:160],
                    "value_eur": (k.get("contract_budget")
                                  or k.get("total_cost_without_vat")),
                    "signed_at": k.get("contract_signed_date"),
                    "link_confidence": 0.95,
                    "link_method": "human_approved",
                }}})
    await db["project_review_queue"].update_one(
        {"_id": ObjectId(item_id)},
        {"$set": {"status": "approved" if accept else "rejected",
                  "decided_at": datetime.now(timezone.utc)}})
    return {"ok": True, "accept": accept}


@router.get("/tender-chain/{tender_id}")
async def tender_chain(
    tender_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Read-only exact-identifier chain for one tender."""
    from backend.core.investsense.chain import build_tender_chain
    from backend.core.investsense.chain_edges import (
        build_materialized_tender_chain,
    )

    try:
        materialized = await build_materialized_tender_chain(
            get_db(), tender_id)
        if materialized is not None:
            return materialized
        return await build_tender_chain(get_db(), tender_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/tenders/{source}/{source_id}/related")
async def tender_related(
    source: str,
    source_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """CPV-aware: συνδεδεμένοι διαγωνισμοί + εταιρείες με ιστορικό."""
    from backend.core.market_graph.tender_graph import cpv_divisions

    db = get_db()
    tender = await db["tenders"].find_one(
        {"source": source, "source_id": source_id})
    if not tender:
        raise HTTPException(status_code=404, detail="Tender not found")
    key = f"{source}:{source_id}"
    divisions = sorted(cpv_divisions(tender.get("cpv_codes")))

    edges = await db["tender_graph_edges"].find(
        {"relation": "TENDER_SIMILAR_TO", "src_key": key},
        {"_id": 0, "dst_key": 1, "score": 1, "shared_depth": 1},
    ).sort("score", -1).limit(10).to_list(10)
    similar: list[dict[str, Any]] = []
    for edge in edges:
        try:
            s, sid = str(edge["dst_key"]).split(":", 1)
        except ValueError:
            continue
        t = await db["tenders"].find_one(
            {"source": s, "source_id": sid},
            {"_id": 0, "source": 1, "source_id": 1, "title": 1,
             "deadline": 1, "cpv_codes": 1, "authority_name": 1,
             "estimated_value_eur": 1, "url": 1})
        if t:
            similar.append({**t, "score": edge.get("score"),
                            "shared_depth": edge.get("shared_depth")})

    comp_edges = await db["tender_graph_edges"].find(
        {"relation": "COMPANY_CPV", "dst_key": {"$in": divisions}},
        {"_id": 0, "src_key": 1, "n_contracts": 1, "total_eur": 1},
    ).sort("n_contracts", -1).limit(40).to_list(40)
    vats = [e["src_key"] for e in comp_edges]
    companies_raw = await db["market_companies"].find(
        {"vat": {"$in": vats}},
        {"_id": 0, "vat": 1, "name": 1, "cpv2": 1, "cpv2_name": 1,
         "n_contracts": 1, "decayed_eur": 1, "pagerank": 1},
    ).to_list(40)
    by_vat = {c["vat"]: c for c in companies_raw}
    companies: list[dict[str, Any]] = []
    for edge in comp_edges:
        c = by_vat.get(edge["src_key"])
        if not c:
            continue
        companies.append({
            **c,
            "cpv_division_contracts": edge.get("n_contracts"),
            "cpv_division_eur": edge.get("total_eur"),
        })
        if len(companies) >= 20:
            break

    return {
        "tender": {"source": source, "source_id": source_id,
                   "title": tender.get("title"),
                   "cpv_codes": tender.get("cpv_codes") or [],
                   "deadline": tender.get("deadline")},
        "cpv_divisions": divisions,
        "similar_tenders": similar,
        "companies": companies,
        "counts": {"similar": len(similar),
                   "companies": len(companies)},
    }


@router.get("/ted-chain/{publication_number}")
async def ted_chain(
    publication_number: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Read-only TED notice -> buyer/CPV chain (exact XML provenance)."""
    from backend.core.investsense.ted_graph import build_ted_chain

    try:
        return await build_ted_chain(get_db(), publication_number)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/company-chain/{vat}")
async def company_chain(
    vat: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Company-centered exact-identifier chain (VAT subject)."""
    from backend.core.investsense.company_chain import build_company_chain

    try:
        return await build_company_chain(get_db(), vat)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/ted-review")
async def ted_review(
    status: str = Query(default="pending", max_length=20),
    limit: int = Query(default=100, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.core.investsense.ted_graph import list_ted_review

    return {"items": await list_ted_review(get_db(), status=status, limit=limit),
            "note": "TED↔tender candidates only; not automatic facts."}


@router.post("/ted-review/{review_id}/decide")
async def ted_review_decide(
    review_id: str, payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    from backend.core.investsense.ted_graph import decide_ted_review

    ok = await decide_ted_review(get_db(), review_id,
                                 accept=bool(payload.get("accept")),
                                 decided_by=user.id)
    if not ok:
        raise HTTPException(status_code=404, detail="review candidate not found")
    return {"ok": True, "accept": bool(payload.get("accept"))}


@router.post("/ted/enrich")
async def ted_enrich(
    limit: int = Query(default=10, ge=1, le=50),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    from backend.core.investsense.ted_graph import enrich_pending_notices

    return await enrich_pending_notices(get_db(), limit=limit)


@router.get("/ownership-review")
async def ownership_review(
    status: str = Query(default="pending", max_length=20),
    limit: int = Query(default=100, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Pending fuzzy ownership/parent candidates; never auto-facts."""
    from backend.core.investsense.ownership import list_review

    return {"items": await list_review(get_db(), status=status, limit=limit),
            "note": "Candidates only; approval does not bypass provenance."}


@router.post("/ownership-review/{review_id}/decide")
async def ownership_review_decide(
    review_id: str, payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    from backend.core.investsense.ownership import decide_review

    ok = await decide_review(get_db(), review_id,
                             accept=bool(payload.get("accept")),
                             decided_by=user.id)
    if not ok:
        raise HTTPException(status_code=404, detail="review candidate not found")
    return {"ok": True, "accept": bool(payload.get("accept"))}


@router.post("/ownership/enrich")
async def ownership_enrich(
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Admin-only GLEIF candidate enrichment (queues, does not write facts)."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    from backend.core.investsense.ownership import gleif_candidates

    return await gleif_candidates(
        get_db(), name=str(payload.get("name") or ""),
        vat=str(payload.get("vat") or ""),
        use_llm=bool(payload.get("use_llm")),
    )


@router.post("/ownership/gemi-documents")
async def ownership_gemi_documents(
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Bounded GEMI assembly-document extraction; review candidates only."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    from backend.core.investsense.gemi_ownership import enrich_company_documents

    try:
        doc_limit = int(payload.get("document_limit") or 2)
    except (TypeError, ValueError):
        doc_limit = 2
    return await enrich_company_documents(
        get_db(), vat=str(payload.get("vat") or ""),
        name=str(payload.get("name") or ""),
        ar_gemi=str(payload.get("ar_gemi") or ""),
        document_limit=max(1, min(3, doc_limit)),
    )


@router.get("")
async def graph_data(
    stage: str | None = Query(default=None),
    authority_name: str | None = Query(default=None),
    include_authorities: bool = Query(default=False),
    view: str = Query(default="live", pattern="^(live|all)$"),
    limit: int = Query(default=1000, ge=10, le=2000),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db()
    q: dict[str, Any] = {}
    if stage:
        q["current_stage"] = stage
    # Χωρίς over-merged «τέρατα» (66 MIS/167 φορείς = δεκάδες έργα κολλημένα!)
    q.setdefault("mis_codes.8", {"$exists": False})
    q.setdefault("authorities.12", {"$exists": False})
    # ΔΙΚΑΙΟ ΔΕΙΓΜΑ ΑΝΑ ΣΤΑΔΙΟ: αλλιώς το sort «πιο πρόσφατο πρώτα» γεμίζει
    # τον γράφο μόνο με προκηρύξεις και τα παλιά στάδια (προσκλήσεις/
    # εντάξεις) εξαφανίζονται — ο γράφος γίνεται «όλα μπλε».
    raw = await db["projects"].find(q).sort("last_seen", -1).limit(limit * 2).to_list(limit * 2)
    by_stage: dict[str | None, list[dict[str, Any]]] = defaultdict(list)
    for p in raw:
        by_stage[_stage(p)].append(p)
    per_stage = max(1, limit // 4)
    projects: list[dict[str, Any]] = []
    for sname in ("tendered", "paid", "included", "funding_call", None):
        projects.extend(by_stage.get(sname, [])[:per_stage])

    # live = ΜΟΝΟ προκηρύξεις/συμβάσεις/πληρωμές — ο καθαρός γράφος για
    # καθημερινή θέα. all = πλήρες (προσκλήσεις/εντάξεις + ζωή).
    if view == "live":
        projects = [p for p in projects if _stage(p) in {"tendered", "paid"}]

    if authority_name and authority_name.strip():
        esc = re.escape(authority_name.strip())
        folded = re.escape(_fold(authority_name))
        projects = [
            p for p in projects
            if any(re.search(f".*{esc}.*", a, re.IGNORECASE)
                   or re.search(f".*{folded}.*", _fold(a), re.IGNORECASE)
                   for a in (p.get("authorities") or []))
        ]

    authority_counts: Counter[str] = Counter()
    for p in projects:
        for a in (p.get("authorities") or []):
            authority_counts[a] += 1
    kept_authorities = {a for a, c in authority_counts.items() if c >= 2}

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen_auth: set[str] = set()
    max_value = max([v for v in (_value(p) for p in projects) if v] or [1])

    # Co-membership: έργα που μοιράζονται τον ίδιο φορέα (για την καθαρή
    # όψη χωρίς authority κόμβους) — ντετερμινιστική σχέση, όχι εκτίμηση.
    projects_by_authority: dict[str, list[str]] = defaultdict(list)
    for p in projects:
        for a in (p.get("authorities") or []):
            if a in kept_authorities:
                projects_by_authority[a].append(p.get("key"))

    for p in projects:
        stage_name = _stage(p)
        value = _value(p)
        nodes.append({
            "id": f"p:{p.get('key')}",
            "label": (p.get("canonical_title") or p.get("title") or "—")[:70],
            "group": "project",
            "color": STAGE_COLORS.get(stage_name or "", DEFAULT_COLOR),
            "stage": stage_name,
            "size": 8 + 22 * (value / max_value) if value else 8,
            "value_eur": value,
            "key": p.get("key"),
            "tendered": bool(stage_name == "tendered"),
            "authorities": (p.get("authorities") or [])[:8],
        })
        if not include_authorities:
            continue
        for a in (p.get("authorities") or []):
            if a not in kept_authorities:
                continue
            if a not in seen_auth:
                seen_auth.add(a)
                nodes.append({
                    "id": f"a:{a}",
                    "label": a[:70],
                    "group": "authority",
                    "color": "#0f172a",
                    "size": 10 + min(12, authority_counts[a] * 2),
                })
            edges.append({"from": f"p:{p.get('key')}", "to": f"a:{a}"})

    if not include_authorities:
        seen_pairs: set[tuple[str, str]] = set()
        for authority, keys in projects_by_authority.items():
            if len(keys) < 2 or len(keys) > 12:
                continue
            for i in range(len(keys)):
                for j in range(i + 1, len(keys)):
                    pair = tuple(sorted((keys[i], keys[j])))
                    if pair in seen_pairs:
                        continue
                    seen_pairs.add(pair)
                    edges.append({"from": f"p:{pair[0]}", "to": f"p:{pair[1]}"})

    return {
        "generated_at": None,
        "stats": {
            "projects": len(projects),
            "authorities": len(seen_auth) if include_authorities else len(projects_by_authority),
            "edges": len(edges),
            "nodes": len(nodes),
        },
        "nodes": nodes,
        "edges": edges,
        "view": view,
        "include_authorities": include_authorities,
        "legend": [
            {"stage": "funding_call", "label": "Χρηματοδότηση/πρόγραμμα", "color": STAGE_COLORS["funding_call"]},
            {"stage": "included", "label": "Ένταξη", "color": STAGE_COLORS["included"]},
            {"stage": "tendered", "label": "Διαγωνισμός/ανάθεση", "color": STAGE_COLORS["tendered"]},
            {"stage": "paid", "label": "Πληρωμές", "color": STAGE_COLORS["paid"]},
            {"stage": None, "label": "Φορέας", "color": "#0f172a"},
        ],
    }


@router.get("/unified/edges")
async def unified_edges(
    entity: str | None = Query(default=None, max_length=300),
    relation: str | None = Query(default=None, max_length=80),
    domain: str | None = Query(default=None, max_length=40),
    as_of: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=100, ge=1, le=1000),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.graph.query import fetch_edges

    org_id = await _graph_org_id(user, org)
    items = await fetch_edges(
        get_db(), entity=entity, relation=relation, domain=domain,
        as_of=as_of, org_id=org_id, limit=limit)
    return {"items": items, "count": len(items), "as_of": as_of}


@router.get("/unified/entity/{entity_id:path}")
async def unified_entity(
    entity_id: str,
    as_of: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=200, ge=1, le=1000),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.graph.query import fetch_edges

    org_id = await _graph_org_id(user, org)
    items = await fetch_edges(
        get_db(), entity=entity_id, as_of=as_of, org_id=org_id, limit=limit)
    return {"entity": entity_id, "items": items, "count": len(items),
            "as_of": as_of}


@router.get("/unified/viewport")
async def unified_viewport(
    focus: str = Query(min_length=2, max_length=300),
    depth: int = Query(default=1, ge=1, le=2),
    limit: int = Query(default=120, ge=20, le=300),
    lens: str = Query(default="verified", pattern="^(verified|all|hypothesis)$"),
    as_of: str | None = Query(default=None, max_length=40),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Bounded neighborhood for the Graph Workspace; never returns the whole graph."""
    from backend.core.graph.viewport import ego_viewport

    org_id = await _graph_org_id(user, org)
    return await ego_viewport(
        get_db(), focus=focus, depth=depth, limit=limit,
        lens=lens, as_of=as_of, org_id=org_id)


@router.get("/unified/matches")
async def unified_matches(
    limit: int = Query(default=20, ge=1, le=50),
    min_score: float = Query(default=0.45, ge=0.0, le=1.0),
    value_min: float | None = Query(default=None, ge=0),
    match_id: str | None = Query(default=None, max_length=64),
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Matches as a graph layer: company → match → authority."""
    from backend.core.graph.schema import authority_node, company_node, tender_node
    from backend.db.repositories import match_repo

    if match_id:
        raw_match_id = match_id[6:] if match_id.startswith("match:") else match_id
        doc = await match_repo.get_for_user(user.id, raw_match_id)
        rows = [doc] if doc else []
        total = 1 if doc else 0
    else:
        rows, total = await match_repo.list_for_user(
            user.id, min_score=min_score, limit=limit,
            value_min=value_min, future_only=True, unique_tenders=True,
        )
    company = company_node(user.vat_number)
    company_label = str(user.company_name or user.vat_number or "Η εταιρεία μου")
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    if company:
        nodes[company] = {
            "id": company, "label": company_label, "type": "company",
            "degree": 0, "is_focus": True,
        }
    for row in rows:
        match_id = "match:" + str(row.get("_id") or "")
        tender_id = tender_node(
            row.get("tender_source"), row.get("tender_source_id"))
        authority_id = authority_node(row.get("tender_authority_name"))
        title = str(row.get("tender_title") or row.get("product_name") or "Match")
        description = "score " + str(round(float(row.get("score") or 0) * 100)) + "%"
        if row.get("tender_estimated_value_eur") is not None:
            description += " · €" + format(
                float(row["tender_estimated_value_eur"]), ",.0f")
        if row.get("tender_deadline"):
            description += " · λήξη " + str(row["tender_deadline"])[:10]
        reasons: list[str] = []
        if row.get("ai_gate_reason"):
            reasons.append(str(row["ai_gate_reason"]))
        breakdown = row.get("score_breakdown") or {}
        for key, label in (
            ("matched_cpv_codes", "CPV"),
            ("matched_keywords", "Λέξεις"),
            ("matched_concepts", "Έννοιες"),
        ):
            values = breakdown.get(key) or []
            if values:
                reasons.append(label + ": " + ", ".join(map(str, values[:4])))
        nodes[match_id] = {
            "id": match_id,
            "label": title[:62],
            "type": "match",
            "degree": 0,
            "description": description,
            "score": row.get("score"),
            "tender_id": tender_id,
            "tender_title": title,
            "authority": str(row.get("tender_authority_name") or ""),
            "authority_id": authority_id,
            "reasons": reasons[:6],
            "url": row.get("tender_url"),
        }
        if authority_id:
            nodes[authority_id] = {
                "id": authority_id,
                "label": str(row.get("tender_authority_name") or authority_id)[:110],
                "type": "authority",
                "degree": 0,
            }
        if company:
            edges.append({
                "id": "match-company:" + match_id,
                "src": company, "dst": match_id,
                "relation": "HAS_MATCH", "status": "predicted",
                "source_tier": "D", "source": "match_repo",
            })
        if authority_id:
            edges.append({
                "id": "match-authority:" + match_id,
                "src": match_id, "dst": authority_id,
                "relation": "PUBLISHED_BY", "status": "inferred",
                "source_tier": "A", "source": "match_repo",
            })
    for node in nodes.values():
        node["degree"] = sum(
            1 for edge in edges
            if edge["src"] == node["id"] or edge["dst"] == node["id"])
    return {
        "mode": "matches",
        "focus": company,
        "nodes": list(nodes.values()),
        "edges": edges,
        "count": len(rows),
        "total": total,
        "lens": "matches",
        "note": "Match layer: score = compatibility, όχι πιθανότητα νίκης.",
    }


@router.get("/unified/match-evidence")
async def unified_match_evidence(
    match_id: str = Query(min_length=4, max_length=64),
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    """Real award activity around a match: authority history + own company."""
    from backend.db.repositories import match_repo

    raw_id = match_id[6:] if match_id.startswith("match:") else match_id
    doc = await match_repo.get_for_user(user.id, raw_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Match not found")
    db = get_db()
    authority = str(doc.get("tender_authority_name") or "").strip()
    auth_filter = {"tender_authority": authority} if authority else None
    authority_total = 0
    recent: list[dict[str, Any]] = []
    if auth_filter:
        authority_total = await db["tender_awards"].count_documents(auth_filter)
        cursor = db["tender_awards"].find(
            auth_filter,
            {"tender_title": 1, "award_contractor": 1, "award_org": 1,
             "award_amount_eur": 1, "award_date": 1, "award_afm": 1},
        ).sort("award_date", -1).limit(5)
        recent = await cursor.to_list(5)
    company_total = 0
    company_recent: list[dict[str, Any]] = []
    if user.vat_number:
        company_filter = {"contractor_afm": str(user.vat_number)}
        company_total = await db["awards"].count_documents(company_filter)
        cursor = db["awards"].find(
            company_filter,
            {"subject": 1, "contractor_name": 1, "amount_eur": 1, "issue_date": 1},
        ).sort("issue_date", -1).limit(3)
        company_recent = await cursor.to_list(3)
    return {
        "found": True,
        "match_id": raw_id,
        "authority": authority,
        "authority_awards": {
            "count": authority_total,
            "recent": [{
                "title": row.get("tender_title"),
                "contractor": row.get("award_contractor") or row.get("award_org"),
                "amount_eur": row.get("award_amount_eur"),
                "date": row.get("award_date"),
                "afm": row.get("award_afm"),
            } for row in recent],
        },
        "company_awards": {
            "count": company_total,
            "vat": user.vat_number,
            "recent": [{
                "subject": row.get("subject"),
                "contractor": row.get("contractor_name"),
                "amount_eur": row.get("amount_eur"),
                "date": row.get("issue_date"),
            } for row in company_recent],
        },
        "note": "Καταγεγραμμένες αναθέσεις, όχι εγγύηση μελλοντικής νίκης.",
    }


@router.get("/unified/tender-resolve")
async def unified_tender_resolve(
    q: str = Query(min_length=1, max_length=220),
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    """Resolve «πώς θα πάρω τον διαγωνισμό X» to a match/tender node."""
    from backend.core.graph.tender_resolve import resolve_tender

    return await resolve_tender(user.id, q)


@router.get("/unified/clusters")
async def unified_clusters(
    as_of: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=80, ge=10, le=200),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Aggregated LOD overview; never returns the full edge ledger."""
    from backend.core.graph.clusters import overview_clusters

    org_id = await _graph_org_id(user, org)
    return await overview_clusters(
        get_db(), as_of=as_of, org_id=org_id, limit=limit)


@router.get("/unified/clusters/{entity_type}")
async def unified_cluster_type(
    entity_type: str,
    as_of: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=30, ge=5, le=100),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Top entities of one type for LOD drilldown."""
    from backend.core.graph.clusters import top_entities_for_type

    org_id = await _graph_org_id(user, org)
    return await top_entities_for_type(
        get_db(), entity_type, limit=limit, as_of=as_of, org_id=org_id)


@router.get("/unified/resolve")
async def unified_resolve(
    q: str = Query(min_length=2, max_length=160),
    limit: int = Query(default=8, ge=1, le=20),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Resolve company/authority names or VAT to canonical graph ids."""
    from backend.core.graph.viewport import resolve_entities

    org_id = await _graph_org_id(user, org)
    return await resolve_entities(get_db(), q, limit=limit, org_id=org_id)


@router.get("/unified/genesis")
async def unified_genesis(
    vat: str = Query(min_length=9, max_length=15),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """VAT → canonical company node + first deterministic graph insights."""
    from backend.core.graph.genesis import genesis_for_vat

    org_id = await _graph_org_id(user, org)
    return await genesis_for_vat(get_db(), vat, org_id=org_id)


@router.get("/unified/routes")
async def unified_routes(
    src: str = Query(min_length=2, max_length=300),
    dst: str = Query(min_length=2, max_length=300),
    max_hops: int = Query(default=3, ge=1, le=4),
    limit: int = Query(default=5, ge=1, le=10),
    as_of: str | None = Query(default=None, max_length=40),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Deterministic route alternatives for the Graph Workspace."""
    from backend.core.graph.routes import find_routes

    org_id = await _graph_org_id(user, org)
    return await find_routes(
        get_db(), src=src, dst=dst, max_hops=max_hops,
        limit=limit, as_of=as_of, org_id=org_id)


@router.get("/unified/path")
async def unified_path(
    src: str = Query(min_length=2, max_length=300),
    dst: str = Query(min_length=2, max_length=300),
    max_hops: int = Query(default=3, ge=1, le=4),
    as_of: str | None = Query(default=None, max_length=40),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.graph.query import shortest_path

    org_id = await _graph_org_id(user, org)
    return await shortest_path(
        get_db(), src=src, dst=dst, max_hops=max_hops,
        as_of=as_of, org_id=org_id)


@router.get("/unified/brief")
async def unified_brief(
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Customer-facing group brief from exact public contract evidence."""
    from backend.core.graph.brief import build_org_brief
    from backend.db.repositories import organization_repo

    if not org:
        orgs = await organization_repo.list_orgs_for_user(user.id)
        org = orgs[0] if orgs else None
    if not org:
        raise HTTPException(status_code=403, detail="org context required")
    return await build_org_brief(get_db(), org["_id"])


@router.get("/unified/model")
async def unified_model(
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Read-only model status; never returns artifact bytes or predictions."""
    from backend.config import get_settings
    from backend.core.graph.model import load_active_model
    from backend.core.graph.preview import preview_allowed

    artifact = await load_active_model(get_db())
    settings = get_settings()
    if not artifact:
        return {"available": False, "predictions_enabled": False}
    validation = artifact.get("validation") or {}
    return {
        "available": True,
        "version": artifact.get("version"),
        "status": artifact.get("status"),
        "production_ready": bool(artifact.get("production_ready")),
        "decision_mode": (validation.get("decision_mode")
                          or artifact.get("decision_mode")),
        "validation_period": validation.get("validation_period"),
        "validation_gate": validation.get("validation_gate"),
        "production_gate": validation.get("production_gate"),
        "predictions_enabled": bool(settings.graph_predictions_enabled
                                    and artifact.get("production_ready")),
        "preview_enabled": preview_allowed(settings, org, user),
        "org": (org or {}).get("name") or "",
    }


@router.post("/unified/evidence/feedback", status_code=201)
async def unified_evidence_feedback(
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.graph.model import load_active_model
    from backend.core.graph.outcomes import add_feedback

    if not org:
        raise HTTPException(status_code=403, detail="org context required")
    verdict = str(payload.get("verdict") or "")
    try:
        artifact = await load_active_model(get_db())
        out = await add_feedback(
            get_db(), org_id=org["_id"], user_id=user.id,
            module=str(payload.get("module") or "unknown")[:40],
            src=str(payload.get("src") or "")[:300],
            dst=str(payload.get("dst") or "")[:300],
            relation=str(payload.get("relation") or "")[:80],
            verdict=verdict,
            note=str(payload.get("note") or ""),
            model_version=(artifact or {}).get("version"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"ok": True, **out}


@router.get("/unified/model/health")
async def unified_model_health(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Internal weekly model-health/readiness report (admin only)."""
    from backend.core.graph.health import build_health_report

    if not getattr(user, "is_admin", False):
        raise HTTPException(status_code=403, detail="admin only")
    return await build_health_report(get_db())


@router.get("/unified/outcomes/readiness")
async def unified_outcomes_readiness(
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.graph.outcomes import ledger_readiness, readiness

    if not org:
        raise HTTPException(status_code=403, detail="org context required")
    return {**await readiness(get_db()),
            "ledger": await ledger_readiness(get_db())}


@router.post("/unified/outcomes/resolve")
async def unified_outcomes_resolve(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.core.graph.outcomes import resolve, resolve_ledger

    if not getattr(user, "is_admin", False):
        raise HTTPException(status_code=403, detail="admin only")
    return {"feedback": await resolve(get_db()),
            "ledger": await resolve_ledger(get_db())}


@router.get("/unified/preview")
async def unified_preview(
    company: str = Query(min_length=2, max_length=30),
    limit: int = Query(default=10, ge=1, le=20),
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    """Research-preview ranking; rank-only and never an automated decision."""
    from backend.config import get_settings
    from backend.core.graph.preview import build_preview, preview_allowed

    if not preview_allowed(get_settings(), org, user):
        raise HTTPException(status_code=403,
                            detail="Research Preview δεν είναι διαθέσιμο για αυτόν τον org.")
    out = await build_preview(get_db(), company, limit=limit)
    if not out.get("available"):
        raise HTTPException(status_code=404,
                            detail=out.get("reason") or "no candidates")
    try:
        from backend.core.graph.outcomes import log_preview_predictions

        await log_preview_predictions(
            get_db(), org_id=(org or {}).get("_id"), user_id=user.id,
            company=str(out.get("company") or company),
            candidates=out.get("candidates") or [],
            model_version=out.get("model_version"), limit=10)
    except Exception as exc:  # noqa: BLE001
        logger.warning("graph preview ledger failed: {}", exc)
    return {**out, "org": (org or {}).get("name") or ""}


@router.post("/unified/preview/feedback", status_code=201)
async def unified_preview_feedback(
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from datetime import datetime, timezone
    from backend.config import get_settings
    from backend.core.graph.preview import preview_allowed

    if not preview_allowed(get_settings(), org, user):
        raise HTTPException(status_code=403,
                            detail="Research Preview δεν είναι διαθέσιμο για αυτόν τον org.")
    verdict = str(payload.get("verdict") or "")
    if verdict not in ("relevant", "not_relevant", "unsure"):
        raise HTTPException(status_code=422, detail="invalid verdict")
    authority = str(payload.get("authority") or "")[:300]
    if not authority:
        raise HTTPException(status_code=422, detail="authority required")
    db = get_db()
    artifact = await db["ml_models"].find_one(
        {"kind": "graph_contract_link", "active": True},
        {"version": 1})
    doc = {
        "org_id": (org or {}).get("_id"),
        "user_id": user.id,
        "company": str(payload.get("company") or "")[:30],
        "authority": authority,
        "verdict": verdict,
        "note": str(payload.get("note") or "")[:1000],
        "model_version": (artifact or {}).get("version"),
        "created_at": datetime.now(timezone.utc),
    }
    await db["graph_prediction_feedback"].insert_one(doc)
    return {"ok": True, "verdict": verdict}


@router.get("/unified/quality")
async def unified_quality(
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
) -> dict[str, Any]:
    from backend.core.graph.builder import graph_quality

    org_id = await _graph_org_id(user, org)
    return await graph_quality(get_db(), org_id=org_id)
