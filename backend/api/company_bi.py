"""Company BI API — το BI του ΙΔΙΟΥ του χρήστη (Business+).

Flows: funnel πωλήσεων, forward pipeline (αξία × πιθανότητες από το
ιστορικό του), deadline radar, matcher fit, τάση 6 μηνών. Όλα user-scoped.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.core.company_bi.service import (
    funnel,
    matcher_fit,
    median_response_days,
    monthly_trend,
    pipeline,
)
from backend.db.mongo import get_db
from backend.deps import require_feature
from backend.models.user import User

router = APIRouter(prefix="/api/company-bi", tags=["company-bi"])

_MATCH_PROJECTION = {
    "user_status": 1, "user_feedback_at": 1, "created_at": 1, "score": 1,
    "ai_gate_decision": 1, "tender_id": 1, "tender_title": 1,
    "tender_authority_name": 1, "tender_deadline": 1, "tender_source": 1,
    "tender_source_id": 1,
}


@router.get("/summary")
async def company_bi_summary(
    user: User = Depends(require_feature("company_bi")),
) -> dict[str, Any]:
    db = get_db()
    docs = [d async for d in db["matches"].find(
        {"user_id": user.id, "product_deleted_at": None},
        _MATCH_PROJECTION,
    ).limit(5000)]

    # Αξίες: join στα tenders (structured estimated_value_eur) για τα ανοιχτά.
    open_ids = [d.get("tender_id") for d in docs
                if d.get("user_status") in ("interested", "drafted") and d.get("tender_id")]
    value_by_tender: dict[str, float] = {}
    if open_ids:
        async for t in db["tenders"].find(
                {"_id": {"$in": open_ids}}, {"estimated_value_eur": 1}):
            if t.get("estimated_value_eur"):
                value_by_tender[str(t["_id"])] = float(t["estimated_value_eur"])

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "funnel": funnel(docs),
        "matcher_fit": matcher_fit(docs),
        "response_days_median": median_response_days(docs),
        "trend": monthly_trend(docs, months=6),
        "pipeline": pipeline(docs, value_by_tender),
    }


_AWARDS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_AWARDS_TTL_SEC = 600.0


def invalidate_awards_cache(user_id: Any) -> None:
    _AWARDS_CACHE.pop(str(user_id), None)


@router.get("/awards")
async def company_bi_awards(
    refresh: bool = False,
    user: User = Depends(require_feature("company_bi")),
) -> dict[str, Any]:
    """Phase 2: το πραγματικό ιστορικό νικών από ΚΗΜΔΗΣ (join στο ΑΦΜ),
    price positioning vs αγορά, ανταγωνιστές, ανανεώσεις συμβολαίων."""
    key = str(user.id)
    cached = _AWARDS_CACHE.get(key)
    now = time.monotonic()
    if not refresh and cached and now - cached[0] < _AWARDS_TTL_SEC:
        return cached[1]

    from backend.core.company_bi.awards import load_awards
    from backend.core.company_bi.vat_flow import resolve_user_vat

    vat = await resolve_user_vat(get_db(), user)
    payload = await load_awards(get_db(), vat)
    _AWARDS_CACHE[key] = (now, payload)
    return payload


@router.get("/portfolio")
async def company_bi_portfolio(
    user: User = Depends(require_feature("company_bi")),
) -> dict[str, Any]:
    """Portfolio: σύνολα, exposures (κλάδος/φορέας/περιοχή) και trend 30 ημερών."""
    from backend.core.company_bi.snapshots import aggregate_portfolio, build_entries

    db = get_db()
    entries = await build_entries(db, user)
    summary = aggregate_portfolio(entries)
    trend: list[dict[str, Any]] = []
    async for row in db["portfolio_snapshots"].find(
        {"user_id": user.id},
        {"day": 1, "open_count": 1, "expected_eur": 1, "pipeline_value_eur": 1, "_id": 0},
    ).sort("day", 1).limit(120):
        trend.append({
            "day": row.get("day"),
            "open_count": row.get("open_count"),
            "expected_eur": row.get("expected_eur"),
            "pipeline_value_eur": row.get("pipeline_value_eur"),
        })
    econ = getattr(user, "economics", None) or {}
    return {
        **summary,
        "trend": trend[-30:],
        "margin_pct": econ.get("default_margin_pct"),
        "margin_source": "user" if econ.get("default_margin_pct") is not None else "default",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


class OptimizePayload(BaseModel):
    budget_eur: float | None = Field(default=None, ge=0, le=100_000_000)
    horizon_days: int = Field(default=90, ge=7, le=365)
    max_sector_share: float | None = Field(default=None, gt=0, le=1)


@router.post("/optimize")
async def company_bi_optimize(
    payload: OptimizePayload | None = None,
    user: User = Depends(require_feature("capital_allocation")),
) -> dict[str, Any]:
    """Optimizer: πρόταση bid portfolio με ορατούς περιορισμούς (Enterprise)."""
    from backend.core.company_bi.optimizer import optimize
    from backend.core.company_bi.snapshots import build_entries

    body = payload or OptimizePayload()
    entries = await build_entries(get_db(), user)
    econ = getattr(user, "economics", None) or {}
    return optimize(
        entries, econ,
        budget_eur=body.budget_eur,
        horizon_days=body.horizon_days,
        max_sector_share=body.max_sector_share,
    )


_BACKTEST_CACHE: dict[str, Any] = {"at": 0.0, "data": None}


@router.get("/backtest")
async def company_bi_backtest(
    user: User = Depends(require_feature("capital_allocation")),
) -> dict[str, Any]:
    """Backtesting: ιστορική μέτρηση στρατηγικών από τον project graph."""
    import time as _time

    from backend.core.company_bi.backtest import backtest_report

    cached = _BACKTEST_CACHE.get("data")
    if cached and _time.monotonic() - float(_BACKTEST_CACHE.get("at") or 0) < 1800:
        return cached
    docs = [d async for d in get_db()["projects"].find(
        {}, {"stage_history": 1, "key": 1}).limit(3000)]
    report = backtest_report(docs)
    _BACKTEST_CACHE["data"] = report
    _BACKTEST_CACHE["at"] = _time.monotonic()
    return report


@router.get("/consultant")
async def consultant_latest(
    user: User = Depends(require_feature("company_bi")),
) -> dict[str, Any]:
    """Οι τελευταίες στρατηγικές κάρτες του AI Συμβούλου (αν υπάρχουν)."""
    from backend.core.company_bi.consultant import latest

    payload = await latest(get_db(), user)
    return payload or {"cards": [], "needs_data": [], "generated_at": None, "stale": False}


@router.post("/consultant/refresh")
async def consultant_refresh(
    user: User = Depends(require_feature("company_bi")),
) -> dict[str, Any]:
    """Παράγει νέα ανάλυση — με σεβασμό στο μηνιαίο όριο AI ενεργειών."""
    from backend.core.billing.plans import effective_plan, limit_for
    from backend.core.company_bi.consultant import generate
    from backend.core.usage import bump, get_month

    limit = limit_for(user, "ai_actions_month")
    used = (await get_month(user.id)).get("ai_actions", 0)
    if limit is not None and used >= limit:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "upgrade_required",
                "feature": "ai_actions",
                "plan": effective_plan(user),
                "message": "Έφτασες το μηνιαίο όριο AI ενεργειών του πλάνου σου.",
            },
        )
    payload = await generate(get_db(), user, force=True)
    await bump(user.id, "ai_actions")
    return payload


async def _intel_org_id(request: Request, user: User):
    """Org για το Intel Room: Host context → org μέλους → admin fallback."""
    from backend.db.repositories import organization_repo

    try:
        from backend.deps import current_org

        org = await current_org(request)
        if org is not None and await organization_repo.is_member(
                org["_id"], user.id):
            return org["_id"]
    except Exception:  # noqa: BLE001
        pass
    orgs = await organization_repo.list_orgs_for_user(user.id)
    if orgs:
        return orgs[0]["_id"]
    return None


@router.get("/intel")
async def company_bi_intel(
    request: Request,
    user: User = Depends(require_feature("company_bi")),
) -> dict[str, Any]:
    """Intel Room για το Company BI — ίδια org-scoped δεδομένα με InvestSense.

    Additive/read-only: profiles + hits, με έμφαση στα hits που αφορούν το
    ΑΦΜ/όνομα της ίδιας της εταιρείας. Δεν αλλάζει p_win/EV.
    """
    from backend.core.company_bi.vat_flow import resolve_user_vat
    from backend.core.investsense import intel_watch

    db = get_db()
    org_id = await _intel_org_id(request, user)
    if org_id is None:
        return {
            "vat": None,
            "company_name": None,
            "profiles": [],
            "hits": [],
            "company_hits": [],
            "note": "Δεν υπάρχει οργανισμός για Intel Room.",
        }
    vat = await resolve_user_vat(db, user)

    company_name = ""
    if vat:
        mc = await db["market_companies"].find_one(
            {"vat": vat}, {"name": 1})
        if mc:
            company_name = str(mc.get("name") or "")
        if not company_name:
            cc = await db["company_cards"].find_one(
                {"afm": vat}, {"name": 1})
            if cc:
                company_name = str(cc.get("name") or "")

    name_f = intel_watch._fold(company_name) if company_name else ""
    hits = await intel_watch.list_hits(db, org_id, limit=30)
    company_hits: list[dict[str, Any]] = []
    for h in hits:
        matched = False
        for e in h.get("entities") or []:
            if not isinstance(e, dict):
                continue
            if vat and str(e.get("afm") or "") == vat:
                matched = True
                break
            ent = intel_watch._fold(str(e.get("name") or ""))
            if name_f and ent and len(name_f) >= 4 and (
                    name_f in ent or ent in name_f):
                matched = True
                break
        h["company_match"] = matched
        if matched:
            company_hits.append(h)

    profiles = await intel_watch.list_sets(db, org_id)
    return {
        "vat": vat,
        "company_name": company_name or None,
        "profiles": profiles,
        "hits": hits,
        "company_hits": company_hits,
        "note": (
            "Read-only Intel Room. Τα hits είναι org-scoped· τα company_hits "
            "ταιριάζουν με το ΑΦΜ/όνομα της εταιρείας. Δεν αλλάζει p_win/EV."
        ),
    }
