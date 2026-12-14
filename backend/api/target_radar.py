"""API — Target Radar (InvestSense tab: Deal Sourcing v0)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/target-radar", tags=["target-radar"])


async def _espa_vats(db: Any) -> set[str]:
    """ΑΦΜ με χρηματοδότηση ΕΣΠΑ (από τα invest signals)."""
    from backend.core.market_graph.companies import normalize_vat

    out: set[str] = set()
    try:
        for v in await db.invest_companies.distinct("signals.contractor_afm"):
            nv = normalize_vat(v)
            if nv and nv.isdigit():
                out.add(nv)
    except Exception:  # noqa: BLE001
        pass
    return out


@router.get("/search")
async def search_companies(
    request: Request,
    q: str = Query(min_length=2, max_length=80),
    limit: int = Query(default=10, ge=1, le=25),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Ψαχτήρι εταιρειών του γράφου — όνομα/aliases (7 λεπτά εργασίας…)."""
    import re as _re

    from backend.core.market_graph.companies import normalize_vat
    from backend.core.semantic.canonical import canonical_key
    from backend.core.tenancy import resolve_org_for_user
    from backend.core.watchlist.matching import _norm

    db = get_db()
    org = await resolve_org_for_user(
        request.headers.get("host", ""), user.id)
    watched: set[str] = set()
    if org is not None:
        try:
            watched = {
                str(v) for v in await db.invest_sentinel_watch.distinct(
                    "vat", {"org_id": org["_id"]})
            }
        except Exception:  # noqa: BLE001
            watched = set()
    query = str(q).strip()
    if not query:
        return {"items": []}
    esc = _re.escape(query)
    key_prefix = canonical_key("organization", query)[:40]
    ors: list[dict[str, Any]] = [
        {"name": {"$regex": esc, "$options": "i"}},
        {"aliases": {"$regex": esc, "$options": "i"}},
    ]
    if key_prefix:
        ors.append({"name_key": {"$regex": "^" + _re.escape(key_prefix),
                                 "$options": "i"}})
    if normalize_vat(query).isdigit() and len(normalize_vat(query)) == 9:
        ors.append({"vat": normalize_vat(query)})

    found: list[dict[str, Any]] = []
    async for d in db.market_companies.find(
            {"$or": ors},
            {"vat": 1, "name": 1, "aliases": 1, "decayed_eur": 1,
             "n_contracts": 1, "n_orgs": 1, "cpv2_name": 1, "monitored": 1,
             "sanctions.hit": 1, "pagerank": 1},
    ).sort("decayed_eur", -1).limit(limit * 4):
        found.append({
            "vat": d.get("vat"), "name": d.get("name"),
            "decayed_eur": d.get("decayed_eur"),
            "n_contracts": d.get("n_contracts"),
            "n_orgs": d.get("n_orgs"),
            "sector": d.get("cpv2_name"),
            "monitored": (str(d.get("vat")) in watched if org is not None
                          else bool(d.get("monitored"))),
            "sanctions_hit": bool((d.get("sanctions") or {}).get("hit")),
        })
    # καλύτερο σκορ: exact-fold > prefix > contains
    qn = _norm(query)

    def score(it: dict[str, Any]) -> int:
        nm = _norm(it.get("name") or "")
        if nm == qn:
            return 0
        if nm.startswith(qn):
            return 1
        if qn in nm:
            return 2
        return 3

    found.sort(key=lambda it: (score(it), -(it.get("decayed_eur") or 0)))
    return {"items": found[:limit], "query": query}


@router.get("")
async def target_radar(
    cpv2: str | None = Query(default=None, max_length=4),
    min_growth: float | None = Query(default=None),
    min_eur: float | None = Query(default=None),
    espa: bool = Query(default=False),
    fdi_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Screening εταιρειών με ΠΑΡΑΓΟΝΤΕΣ — όχι σύσταση, ΕΙΚΟΝΑ."""
    from backend.core.market_graph.companies import normalize_vat
    from backend.core.market_graph.radar import fdi_flag, score_target

    db = get_db()
    q: dict[str, Any] = {"name": {"$ne": "—"}}
    if min_eur is not None:
        q["decayed_eur"] = {"$gte": float(min_eur)}
    if cpv2 and str(cpv2).strip().isdigit():
        q["cpv2"] = str(cpv2).strip()[:2]

    cur = db.market_companies.find(
        q,
        {"vat": 1, "name": 1, "decayed_eur": 1, "total_eur": 1, "n_contracts": 1,
         "n_orgs": 1, "growth_pct": 1, "cpv2": 1, "cpv2_name": 1,
         "pagerank": 1, "n_suspect": 1, "eur_24m": 1, "eur_prev24m": 1,
         "sanctions.hit": 1},
    ).sort("decayed_eur", -1).limit(600)
    companies = [d async for d in cur]

    espa_set = await _espa_vats(db)
    rows: list[dict[str, Any]] = []
    for c in companies:
        vat = normalize_vat(c.get("vat"))
        esp = vat in espa_set
        if espa and not esp:
            continue
        g = c.get("growth_pct")
        if min_growth is not None:
            if not isinstance(g, (int, float)) or g < float(min_growth):
                continue
        fdi = fdi_flag(c.get("cpv2_name"))
        if fdi_only and not fdi:
            continue
        san_hit = bool((c.get("sanctions") or {}).get("hit"))
        s = score_target({**c, "sanctions_hit": san_hit}, espa=esp)
        rows.append({
            "vat": c.get("vat"),
            "name": c.get("name"),
            "decayed_eur": c.get("decayed_eur"),
            "total_eur": c.get("total_eur"),
            "n_contracts": c.get("n_contracts"),
            "n_orgs": c.get("n_orgs"),
            "growth_pct": g,
            "eur_24m": c.get("eur_24m"),
            "eur_prev24m": c.get("eur_prev24m"),
            "cpv2": c.get("cpv2"),
            "cpv2_name": c.get("cpv2_name"),
            "fdi": fdi,
            "espa": esp,
            "sanctions_hit": san_hit,
            "n_suspect": c.get("n_suspect") or 0,
            "score": s["score"],
            "factors": s["factors"],
        })
    rows.sort(key=lambda r: -float(r["score"]))
    return {
        "items": rows[:limit],
        "total_scored": len(rows),
        "note": ("Ντετερμινιστικό screening δημόσιων δεδομένων (ΚΗΜΔΗΣ/ΕΣΠΑ/"
                 "ΓΕΜΗ) — ΔΕΝ είναι επενδυτική σύσταση."),
    }
