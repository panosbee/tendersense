"""API — Portfolio Sentinel (monitoring + alerts feed)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])


async def _org_for(request: Request, user: User):
    from backend.core.tenancy import resolve_org_for_user

    return await resolve_org_for_user(request.headers.get("host", ""), user.id)


class MonitorPayload(BaseModel):
    vat: str = Field(min_length=5, max_length=20)
    monitored: bool = True


@router.get("/shock")
async def shock_sim(
    vat: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """«Τι θα γίνει αν κλονιστεί αυτή η εταιρεία;» — ΚΗΜΔΗΣ graph shock."""
    from backend.core.investsense.propagation import propagate_shock_graph
    from backend.core.market_graph.companies import normalize_vat

    db = get_db()
    nvat = normalize_vat(vat)
    out = await propagate_shock_graph(db, nvat)
    if out is None:
        co = await db.market_companies.find_one({"vat": nvat}, {"name": 1})
        if co is None:
            raise HTTPException(status_code=404,
                                detail="Ο ΑΦΜ δεν υπάρχει.")
        return {"available": False, "name": co.get("name"),
                "reason": "Χωρίς συμβάσεις για προσομοίωση."}
    return {
        "available": True,
        "name": out.get("contractor"),
        "authorities_count": out.get("authorities_count"),
        "total_at_risk_eur": out.get("total_at_risk_eur"),
        "impacted_authorities": (out.get("impacted_authorities") or [])[:8],
        "summary": out.get("summary"),
        "disclaimer": out.get("disclaimer"),
    }


@router.get("/sentinel")
async def sentinel_feed(
    request: Request,
    limit: int = 50,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Alerts feed + monitored εταιρείες + τελευταίο run."""
    org = await _org_for(request, user)
    db = get_db()
    if org is not None:
        from backend.core.investsense.sentinel_org import feed

        return await feed(db, org["_id"], limit=limit)

    from backend.core.market_graph.sentinel import ALERTS, STATE

    monitored = [d async for d in db.market_companies.find(
        {"monitored": True},
        {"vat": 1, "name": 1, "cpv2_name": 1, "n_orgs": 1})]
    mVats = [str(m.get("vat")) for m in monitored]
    alerts = []
    if mVats:
        alerts = [d async for d in db[ALERTS].find(
            {"vat": {"$in": mVats}}, {"_id": 0, "org_id": 0}).sort(
            "created_at", -1).limit(max(1, min(200, limit)))]
    for a in alerts:
        if a.get("created_at") is not None:
            a["created_at"] = a["created_at"].isoformat()
    state = await db[STATE].find_one({"_id": "state"}) or {}
    return {
        "monitored": [{
            "vat": m.get("vat"), "name": m.get("name"),
            "sector": m.get("cpv2_name"), "n_orgs": m.get("n_orgs"),
        } for m in monitored],
        "alerts": alerts,
        "last_run_at": (state.get("last_at").isoformat()
                        if state.get("last_at") else None),
        "note": ("Deterministic early-warning από δημόσια δεδομένα "
                 "(ΚΗΜΔΗΣ/ΓΕΜΗ/κυρώσεις) — ενημέρωση, όχι σύσταση."),
    }


@router.post("/monitor")
async def set_monitor(
    payload: MonitorPayload,
    request: Request,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Toggle παρακολούθησης εταιρείας (κατά ΑΦΜ), org-scoped when possible."""
    from backend.core.market_graph.companies import normalize_vat

    db = get_db()
    vat = normalize_vat(payload.vat)
    doc = await db.market_companies.find_one({"vat": vat}, {"name": 1})
    if doc is None:
        raise HTTPException(status_code=404,
                            detail="Ο ΑΦΜ δεν υπάρχει στον γράφο αγοράς.")
    org = await _org_for(request, user)
    if org is not None:
        from backend.core.investsense.sentinel_org import (
            add_watch, remove_watch, run_org_sentinel,
        )

        org_id = org["_id"]
        if payload.monitored:
            await add_watch(db, org_id, vat, user.id)
            try:
                import asyncio

                asyncio.get_event_loop().create_task(
                    run_org_sentinel(org_id))
            except Exception:  # noqa: BLE001
                pass
        else:
            await remove_watch(db, org_id, vat)
        return {"ok": True, "vat": vat, "name": doc.get("name"),
                "monitored": bool(payload.monitored), "scoped": "org"}

    await db.market_companies.update_one(
        {"vat": vat}, {"$set": {"monitored": bool(payload.monitored)}})
    if not payload.monitored:
        # «έσβησα την εταιρεία → φύγανε και τα alerts της» + ΞΕΧΝΑ το
        # transition state (sanctions.alerted_at) ώστε re-add = fresh alert!
        try:
            await db["portfolio_alerts"].delete_many({"vat": vat})
            await db.market_companies.update_one(
                {"vat": vat}, {"$unset": {"sanctions.alerted_at": ""}})
        except Exception:  # noqa: BLE001
            pass
    # Άμεσο πρώτο sweep σε νέα προσθήκη — alerts + baselines ΧΩΡΙΣ αναμονή
    # (ο sweep κοστίζει ~1s — fail-safe: ποτέ δεν σπάει το toggle).
    if payload.monitored:
        try:
            import asyncio

            from backend.core.market_graph.sentinel import run_sentinel

            asyncio.get_event_loop().create_task(run_sentinel())
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "vat": vat, "name": doc.get("name"),
            "monitored": bool(payload.monitored), "scoped": "legacy"}


@router.post("/sentinel/seen")
async def sentinel_seen(
    request: Request,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Mark the current org's sentinel alerts as seen."""
    org = await _org_for(request, user)
    if org is None:
        return {"ok": True, "marked": 0}
    from backend.core.investsense.sentinel_org import mark_seen

    marked = await mark_seen(get_db(), org["_id"])
    return {"ok": True, "marked": marked}
