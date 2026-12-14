"""Market Intelligence API — «ποιος κερδίζει πού, με τι!»

Τα intel_market docs (42 markets + 672 orgs + discounts) → endpoint!
+ Ο Κάλχας: market_intel tool!
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.deps import require_feature
from backend.models.user import User

router = APIRouter(prefix="/api/intel", tags=["intel"])


class BriefFeedbackIn(BaseModel):
    item_id: str = Field(min_length=1, max_length=120)
    useful: bool | None = None
    actioned: bool | None = None
    reason: str = Field(default="", max_length=1000)


class BriefOutcomeIn(BaseModel):
    item_id: str = Field(min_length=1, max_length=120)
    outcome: str = Field(min_length=3, max_length=20)
    note: str = Field(default="", max_length=1000)
    value_eur: float | None = Field(default=None, ge=0)


class CrossFeedbackIn(BaseModel):
    card_id: str = Field(min_length=1, max_length=64)
    useful: bool | None = None
    actioned: bool | None = None
    reason: str = Field(default="", max_length=1000)


class CrossOutcomeIn(BaseModel):
    card_id: str = Field(min_length=1, max_length=64)
    outcome: str = Field(min_length=3, max_length=20)
    note: str = Field(default="", max_length=1000)
    value_eur: float | None = Field(default=None, ge=0)


async def _brief_org(request: Request, user: User):
    from backend.core.tenancy import resolve_org_for_user
    return await resolve_org_for_user(
        request.headers.get("host", ""), user.id)


@router.get("/brief")
async def intel_brief(
    request: Request,
    user: User = Depends(require_feature("intelligence")),
) -> dict[str, Any]:
    """Decision-first, org-scoped Intel Brief (max 3 evidenced items)."""
    from backend.core.investsense.intel_brief import build_brief

    org = await _brief_org(request, user)
    org_id = org.get("_id") if org else None
    return await build_brief(
        get_db(), org_id=org_id, user_id=user.id,
        vat=str(getattr(user, "vat_number", "") or "").strip() or None,
    )


@router.post("/brief/feedback")
async def intel_brief_feedback(
    payload: BriefFeedbackIn,
    request: Request,
    user: User = Depends(require_feature("intelligence")),
) -> dict[str, Any]:
    from backend.core.investsense.intel_brief import record_feedback

    org = await _brief_org(request, user)
    org_key = org.get("_id") if org else user.id
    return await record_feedback(
        get_db(), org_id=org_key, user_id=user.id,
        item_id=payload.item_id, useful=payload.useful,
        actioned=payload.actioned, reason=payload.reason,
    )


@router.post("/brief/outcome")
async def intel_brief_outcome(
    payload: BriefOutcomeIn,
    request: Request,
    user: User = Depends(require_feature("intelligence")),
) -> dict[str, Any]:
    from backend.core.investsense.intel_brief import record_outcome

    org = await _brief_org(request, user)
    org_key = org.get("_id") if org else user.id
    try:
        return await record_outcome(
            get_db(), org_id=org_key, user_id=user.id,
            item_id=payload.item_id, outcome=payload.outcome,
            note=payload.note, value_eur=payload.value_eur,
        )
    except ValueError as exc:
        from fastapi import HTTPException
        raise HTTPException(400, str(exc)) from None


@router.post("/brief/reconcile")
async def intel_brief_reconcile(
    request: Request,
    user: User = Depends(require_feature("intelligence")),
) -> dict[str, Any]:
    from backend.core.investsense.intel_brief import reconcile_outcomes

    org = await _brief_org(request, user)
    org_key = org.get("_id") if org else user.id
    return await reconcile_outcomes(get_db(), org_id=org_key)


@router.get("/brief/metrics")
async def intel_brief_metrics(
    request: Request,
    user: User = Depends(require_feature("intelligence")),
) -> dict[str, Any]:
    """Org-scoped feedback quality: useful/action/outcome rates."""
    db = get_db()
    org = await _brief_org(request, user)
    org_key = org.get("_id") if org else user.id
    rows = await db["intel_brief_feedback"].aggregate([
        {"$match": {"org_id": org_key}},
        {"$group": {
            "_id": None,
            "feedback": {"$sum": 1},
            "items": {"$addToSet": "$item_id"},
            "useful": {"$sum": {"$cond": [{"$eq": ["$useful", True]}, 1, 0]}},
            "actioned": {"$sum": {"$cond": [{"$eq": ["$actioned", True]}, 1, 0]}},
            "outcomes": {"$sum": {"$cond": [
                {"$and": [{"$ne": ["$outcome", None]}, {"$ne": ["$outcome", "pending"]}]},
                1, 0]}},
        }},
    ]).to_list(1)
    row = rows[0] if rows else {}
    feedback = int(row.get("feedback") or 0)
    items = len(row.get("items") or [])
    useful = int(row.get("useful") or 0)
    actioned = int(row.get("actioned") or 0)
    outcomes = int(row.get("outcomes") or 0)
    return {
        "org_id": str(org_key),
        "feedback": feedback,
        "items": items,
        "useful": useful,
        "actioned": actioned,
        "outcomes": outcomes,
        "useful_rate": round(useful / feedback, 3) if feedback else None,
        "action_rate": round(actioned / items, 3) if items else None,
        "outcome_rate": round(outcomes / items, 3) if items else None,
        "basis": "org-scoped Intel Brief feedback",
    }


@router.get("/cross-domain")
async def cross_domain_brief(
    request: Request,
    user: User = Depends(require_feature("cross_domain")),
) -> dict[str, Any]:
    """Scenario-to-Greek-contract exposure, evidence-first."""
    from backend.core.investsense.cross_domain_brief import build_cross_domain

    org = await _brief_org(request, user)
    org_id = org.get("_id") if org else None
    return await build_cross_domain(
        get_db(), org_id=org_id,
        vat=str(getattr(user, "vat_number", "") or "").strip() or None,
    )


@router.post("/cross-domain/feedback")
async def cross_domain_feedback(
    payload: CrossFeedbackIn,
    request: Request,
    user: User = Depends(require_feature("cross_domain")),
) -> dict[str, Any]:
    from backend.core.investsense.cross_domain_brief import record_feedback

    org = await _brief_org(request, user)
    org_key = org.get("_id") if org else user.id
    return await record_feedback(
        get_db(), org_id=org_key, user_id=user.id,
        card_id=payload.card_id, useful=payload.useful,
        actioned=payload.actioned, reason=payload.reason,
    )


@router.post("/cross-domain/outcome")
async def cross_domain_outcome(
    payload: CrossOutcomeIn,
    request: Request,
    user: User = Depends(require_feature("cross_domain")),
) -> dict[str, Any]:
    from backend.core.investsense.cross_domain_brief import record_outcome

    org = await _brief_org(request, user)
    org_key = org.get("_id") if org else user.id
    try:
        return await record_outcome(
            get_db(), org_id=org_key, user_id=user.id,
            card_id=payload.card_id, outcome=payload.outcome,
            note=payload.note, value_eur=payload.value_eur,
        )
    except ValueError as exc:
        from fastapi import HTTPException
        raise HTTPException(400, str(exc)) from None


@router.get("/cross-domain/metrics")
async def cross_domain_metrics(
    request: Request,
    user: User = Depends(require_feature("cross_domain")),
) -> dict[str, Any]:
    from backend.core.investsense.cross_domain_brief import feedback_metrics

    org = await _brief_org(request, user)
    org_key = org.get("_id") if org else user.id
    return await feedback_metrics(get_db(), org_key)


@router.get("/cross-domain/health")
async def cross_domain_health(
    user: User = Depends(require_feature("cross_domain")),
) -> dict[str, Any]:
    from backend.core.investsense.cross_domain_health import health

    return await health(get_db())


@router.get("/gdelt/events")
async def gdelt_events(
    days: int = Query(default=7, ge=1, le=90),
    company_vat: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=50, ge=1, le=100),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """GDELT 2.0 Events with external geo relevance and exact company linkage."""
    from backend.core.investsense.gdelt_events import list_events

    rows = await list_events(
        get_db(), days=days, company_vat=company_vat, limit=limit)
    return {
        "items": rows,
        "count": len(rows),
        "source": "GDELT Events 2.0",
        "note": "External event signal — not a verified impact claim.",
    }


@router.get("/gdelt/gkg")
async def gdelt_gkg(
    days: int = Query(default=7, ge=1, le=90),
    country: str | None = Query(default=None, max_length=2),
    theme: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=100),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """GDELT GKG themes/organizations with watch-country filtering."""
    from backend.core.investsense.gdelt_gkg import list_documents

    rows = await list_documents(
        get_db(), days=days, country=country, theme=theme, limit=limit)
    return {
        "items": rows,
        "count": len(rows),
        "source": "GDELT GKG 2.0",
        "note": "Themes/orgs/locations are context, not verified impact.",
    }


@router.get("/market")
async def market(
    cpv: str | None = Query(default=None, max_length=8),
    org: str | None = Query(default=None, max_length=20),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """🏆 Ποιοι παίζουν/κερδίζουν σε ένα CPV ή έναν φορέα (από Διαύγεια!)."""
    db = get_db()
    out: dict[str, Any] = {}
    if cpv:
        fam = "".join(ch for ch in cpv if ch.isdigit())[:2]
        doc = await db["intel_market"].find_one({"_id": f"cpv:{fam}"})
        if doc:
            doc.pop("_id", None)
            out["market"] = doc
    if org:
        doc = await db["intel_market"].find_one({"_id": f"org:{org}"})
        if doc:
            doc.pop("_id", None)
            out["org"] = doc
    if not out:
        # Λίστα με τα διαθέσιμα markets!
        rows = await db["intel_market"].find(
            {"kind": "cpv_family"},
            {"cpv_prefix": 1, "awards_n": 1, "total_eur": 1, "orgs_n": 1}
        ).sort("total_eur", -1).limit(20).to_list(20)
        out["markets"] = [{"prefix": r.get("cpv_prefix"),
                           "awards_n": r.get("awards_n"),
                           "total_eur": r.get("total_eur"),
                           "orgs_n": r.get("orgs_n")} for r in rows]
        out["hint"] = "Δώσε cpv=72 ή org=<id> για συγκεκριμένη αγορά."
    return out


@router.get("/targeting")
async def targeting(
    cpv: str = Query(..., max_length=8),
    value_eur: float | None = Query(default=None, ge=0),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """🎯 Targeting: ποιοι παίζουν, εκπτώσεις, και πού χωράς ΕΣΥ!"""
    db = get_db()
    fam = "".join(ch for ch in cpv if ch.isdigit())[:2]
    market = await db["intel_market"].find_one({"_id": f"cpv:{fam}"})
    disc = await db["intel_market"].find_one({"_id": "discounts:overall"})
    out: dict[str, Any] = {"cpv_prefix": fam}
    if market:
        out["market"] = {k: v for k, v in market.items() if k != "_id"}
    if disc:
        out["discounts"] = {k: v for k, v in disc.items() if k != "_id"}
        if value_eur and disc.get("median_pct") is not None:
            med = float(disc["median_pct"]) / 100.0
            out["estimate"] = {
                "your_value_eur": value_eur,
                "typical_award_eur": round(value_eur * (1 + med), -3),
                "basis": f"διάμεσος έκπτωση {disc['median_pct']}% (n={disc['n']})",
            }
    return out


@router.get("/anomalies")
async def anomalies(
    days: int = Query(default=400, ge=30, le=1200),
    limit: int = Query(default=25, ge=1, le=100),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Ανωμαλίες συμβάσεων (flags + IsolationForest) — προς διερεύνηση,
    όχι απόδειξη. Για due diligence / RiskSense."""
    from backend.core.ml.anomaly import scan_anomalies

    return await scan_anomalies(get_db(), days=days, limit=limit)


@router.get("/darkroom")
async def darkroom(
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """🕵️ Dark Room — ISOLATED clearnet OSINT (XDART-Φ port).

    ADMIN/operator view: stats + σχετικά signals + συνθέσεις (raw «χρυσός»).
    TENANT view: ΜΟΝΟ τα επεξεργασμένα reports (συνθέσεις!) — ο raw πυρήνας
    είναι εσωτερικός (απόφαση χρήστη 2026-10-12!). ΠΟΤΕ raw dump του
    dirty pool, ΠΟΤΕ ανάμειξη με verified data.
    """
    from backend.config import get_settings

    db = get_db()
    enabled = bool(getattr(get_settings(), "darkweb_enabled", False))

    pool: dict[str, Any] = {"available": False}
    try:
        total = await db["dark_signals_raw"].count_documents({})
        untriaged = await db["dark_signals_raw"].count_documents(
            {"triaged": False})
        linked = await db["dark_signals_raw"].count_documents(
            {"linked_entities.0": {"$exists": True}})
        gr = await db["dark_signals_raw"].count_documents(
            {"gr_relevant": True})
        pool = {"available": True, "total": total, "untriaged": untriaged,
                "linked_to_graph": linked, "gr_relevant": gr}
    except Exception:  # noqa: BLE001 — fail-safe view
        pass

    relevant: list[dict[str, Any]] = []
    try:
        cursor = db["dark_signals_raw"].find(
            {"$or": [
                {"linked_entities.0": {"$exists": True}},
                {"gr_relevant": True},
                {"triage_result.themes.0": {"$exists": True}},
            ]},
            {"text": 1, "sanitized_summary": 1, "source_type": 1,
             "channel_name": 1, "collected_at": 1, "linked_entities": 1,
             "triage_result": 1, "raw_credibility": 1, "themes": 1,
             "source_url": 1},
        ).sort("collected_at", -1).limit(limit)
        async for d in cursor:
            tr = d.get("triage_result") or {}
            relevant.append({
                "id": str(d.get("_id") or ""),
                "source_type": d.get("source_type"),
                "summary": (d.get("sanitized_summary")
                            or (d.get("text") or "")[:600]),
                "source": d.get("channel_name") or d.get("source_type"),
                "collected_at": d.get("collected_at"),
                "entities": d.get("linked_entities") or [],
                "llm_entities": (tr.get("entities") or [])[:5],
                "themes": (tr.get("themes") or d.get("themes") or []),
                "url": d.get("source_url") or "",
                "verdict": tr.get("verdict"),
            })
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.core.graph.schema import signal_node

        nodes = {}
        for item in relevant:
            node = signal_node(item.get("source_type") or "dark", item.get("id"))
            if node:
                nodes[node] = item
        paths = {}
        if nodes:
            async for edge in db["graph_edges"].find(
                    {"src": {"$in": list(nodes)},
                     "relation": {"$in": ["MENTIONED_IN",
                                          "SIGNAL_LINKED_TO_PROJECT"]}},
                    {"src": 1, "dst": 1, "relation": 1, "source_tier": 1,
                     "status": 1, "confidence": 1}):
                paths.setdefault(edge.get("src"), []).append({
                    "from": edge.get("src"), "to": edge.get("dst"),
                    "relation": edge.get("relation"),
                    "source_tier": edge.get("source_tier"),
                    "status": edge.get("status"),
                    "confidence": edge.get("confidence"),
                })
        for node, item in nodes.items():
            item["graph_paths"] = paths.get(node, [])
            if not item["graph_paths"]:
                from backend.core.graph.schema import company_node, semantic_node
                fallback = []
                for ent in item.get("entities") or []:
                    if not isinstance(ent, dict):
                        continue
                    afm = str(ent.get("afm") or "").strip()
                    target = company_node(afm) if afm else semantic_node(
                        "organization", ent.get("name") or "")
                    if target:
                        fallback.append({
                            "from": node, "to": target,
                            "relation": "MENTIONED_IN",
                            "source_tier": "C",
                            "status": "observed" if afm else "hypothesis",
                            "confidence": 0.8 if afm else 0.4,
                        })
                item["graph_paths"] = fallback[:6]
    except Exception:  # noqa: BLE001
        for item in relevant:
            item["graph_paths"] = []

    syntheses: list[dict[str, Any]] = []
    try:
        cursor = db["dark_whisper_syntheses"].find(
            {}, {"_id": 0}).sort("created_at", -1).limit(limit)
        async for d in cursor:
            syntheses.append({
                "headline": (d.get("hypothesis") or "")[:1500],
                "reasoning": (d.get("reasoning") or "")[:800],
                "verdict": d.get("verdict"),
                "confidence": d.get("confidence"),
                "attribution": (d.get("attribution_text") or "")[:1200],
                "created_at": d.get("created_at"),
                "speculative_nexus": bool(d.get("creative_nexus_used")),
                "research_query": d.get("research_query") or "",
                "research_papers": d.get("research_papers") or [],
            })
    except Exception:  # noqa: BLE001
        pass

    dormant_n = 0
    try:
        dormant_n = await db["dark_whispers_dormant"].count_documents({})
    except Exception:  # noqa: BLE001
        pass

    # 🔒 TENANT VIEW — ΜΟΝΟ επεξεργασμένα reports (ΟΧΙ raw signals!)
    # Ο raw «χρυσός» είναι εσωτερικός (operator/admin — απόφαση χρήστη!)
    if not bool(getattr(user, "is_admin", False)):
        return {
            "enabled": enabled,
            "reports": syntheses,
            "report_count": len(syntheses),
            "note": ("Τα reports είναι προϊόντα ανάλυσης (triage → synthesis) "
                     "από δημόσιες/θεσμικές πηγές — πάντα «προς διερεύνηση», "
                     "ποτέ επιβεβαιωμένα γεγονότα."),
        }

    return {
        "enabled": enabled,
        "clearnet_only": True,
        "isolation": "dirty pool — ΠΟΤΕ ανάμειξη με verified data",
        "pool": pool,
        "relevant_signals": relevant,
        "syntheses": syntheses,
        "dormant_count": dormant_n,
    }


@router.get("/competition")
async def competition(
    limit: int = Query(default=12, ge=1, le=50),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Evidence-locked participant groups from public award/contract docs."""
    db = get_db()
    pipeline = [
        {"$match": {"authority": {"$exists": True, "$nin": [None, ""]}}},
        {"$group": {
            "_id": {"source_id": "$source_id",
                    "tender_source": "$tender_source",
                    "authority": "$authority",
                    "cpv2": "$cpv2",
                    "event_at": "$event_at"},
            "count": {"$sum": 1},
            "winners": {"$sum": {"$cond": [{"$eq": ["$status", "winner"]}, 1, 0]}},
            "rows": {"$push": {"name": "$name", "status": "$status",
                               "vat": "$vat", "ada": "$ada"}},
        }},
        {"$match": {"count": {"$gte": 2}}},
        {"$sort": {"count": -1, "_id.event_at": -1}},
        {"$limit": limit},
    ]
    groups = []
    async for row in db["tender_participants"].aggregate(pipeline):
        key = row.get("_id") or {}
        groups.append({
            "source_id": key.get("source_id"),
            "tender_source": key.get("tender_source"),
            "authority": key.get("authority"),
            "cpv2": key.get("cpv2"),
            "event_at": key.get("event_at"),
            "count": row.get("count"),
            "winners": row.get("winners"),
            "rows": (row.get("rows") or [])[:12],
        })
    return {"groups": groups, "total": len(groups),
            "note": ("Evidence-locked: μόνο τεκμηρωμένες συμμετοχές/αναθέσεις. "
                     "Χωρίς εικασίες για mapped group, χωρίς αυτόματη απόφαση.")}


@router.get("/tender-intel")
async def tender_intel_endpoint(
    tender_id: str = Query(default="", max_length=40),
    name: str = Query(default="", max_length=120),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """🔎 Ο ΣΥΝΔΕΤΗΡΑΣ — τι ξέρουμε για έργο/φορέα/ανάδοχο.

    Verified-only: ΜΟΝΟ entity-verified συσχετίσεις (3499 του γράφου!) —
    πάντα «προς διερεύνηση» με πηγή. (Και για tenants — επιμελημένο!)
    """
    from backend.core.investsense.tender_intel import tender_intelligence

    if not tender_id and not name:
        return {"available": False, "reason": "Δώσε tender_id ή name."}
    return await tender_intelligence(
        get_db(), tender_id=tender_id or "",
        names=[name] if name else None, limit=6)


@router.get("/assessments")
async def assessments(
    tender_id: str = Query(..., max_length=40),
    limit: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Cached evidence-first AI assessments for one tender."""
    from backend.core.investsense import assessments as intel_assessments

    return await intel_assessments.list_tender_assessments(
        get_db(), tender_id, limit=limit)


@router.post("/assessments/run")
async def assessments_run(
    background_tasks: BackgroundTasks,
    tender_id: str = Query(..., max_length=40),
    force: bool = Query(default=False),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Start an AI assessment run in the background (default-on)."""
    from backend.core.investsense import assessments as intel_assessments

    db = get_db()
    started = await intel_assessments.start_tender_assessments(
        db, tender_id, force=force)
    if started.get("started"):
        background_tasks.add_task(
            intel_assessments.run_tender_assessments,
            db, tender_id, force=force)
    return started
