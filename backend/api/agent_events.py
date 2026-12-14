"""Agent events API — ο «Πράκτορας Πελάτη» (Ροή Β: Για εσένα)."""
from __future__ import annotations

import asyncio
from typing import Any

from bson import ObjectId
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from backend.core.agent import agent_events
from backend.deps import require_active_license as get_current_user
from backend.deps import require_supplier
from backend.models.user import User


def _oid(v):
    try:
        return ObjectId(v)
    except Exception:
        return v


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)

router = APIRouter(prefix="/api/agent", tags=["agent"])


class MarkSeenPayload(BaseModel):
    pass


@router.get("/briefing")
async def kalchas_briefing(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Graph-backed login briefing for Kalchas (read-only)."""
    from backend.core.agent.knowledge import graph_snapshot
    from backend.db.mongo import get_db

    return await graph_snapshot(get_db(), user.id)


@router.get("/manifest")
async def agent_system_manifest(
    section: str = Query(default="summary"),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Live system manifest: pages, tools, features, API groups, changelog."""
    from backend.core.agent.manifest import system_manifest

    return system_manifest(section)


@router.get("/events")
async def list_events(
    limit: int = Query(default=30, ge=1, le=100),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.core.ttl_cache import ttl_get, ttl_set

    _ck = f"events:{user.id}:{limit}"
    _hit = ttl_get(_ck)
    if _hit is not None:
        return _hit
    result = await _list_events_inner(limit=limit, user=user)
    ttl_set(_ck, result, 30)
    return result


async def _list_events_inner(
    *,
    limit: int,
    user: User,
) -> dict[str, Any]:
    await agent_events.ensure_indexes()
    events = await agent_events.list_for_user(user.id, limit=100)
    unseen = await agent_events.unseen_count(user.id)
    # Τα «πλούσια» events (προβλέψεις/αγορά) είναι ΣΠΑΝΙΑ (dedup 1/30 μέρες) —
    # το limit 100 τα θάβει κάτω από τον χείμαρρο new_match/deadline.
    # Ξεχωριστό query ώστε να επιβιώνουν πάντα.
    from backend.db.mongo import get_db

    db = get_db()
    insights_docs = await db[agent_events.COLLECTION].find(
        {"user_id": user.id,
         "$or": [{"level": {"$in": ["context", "hypothesis"]}},
                 {"kind": "market_pulse"}]}
    ).sort("created_at", -1).limit(20).to_list(20)
    insights: list[dict[str, Any]] = []
    for d in insights_docs:
        d["id"] = str(d.pop("_id"))
        for key in ("user_id", "tender_id", "match_id"):
            if isinstance(d.get(key), ObjectId):
                d[key] = str(d[key])
        insights.append(d)
    tender_events = [
        e for e in events
        if not (e.get("level") in ("context", "hypothesis") or e.get("kind") == "market_pulse")
    ]
    return {
        "insights": insights,
        "events": tender_events[:limit],
        "unseen": unseen,
    }


@router.post("/events/seen")
async def mark_seen(
    _payload: MarkSeenPayload | None = None,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await agent_events.mark_all_seen(user.id)
    return {"ok": True, "unseen": 0}


@router.get("/prediction-stats")
async def prediction_stats() -> dict[str, Any]:
    """ΔΗΜΟΣΙΟ ταμπλό προβλέψεων — «Brier 0.18 σε 140 υποθέσεις, 12 μήνες».

    Κανείς στην αγορά δεν δημοσιεύει τον αριθμό του — γι' αυτό τον
    δημοσιεύουμε. Αυτό ενδιαφέρει επενδυτή.
    """
    from backend.core.agent import predictions

    await predictions.ensure_indexes()
    return await predictions.stats()


@router.get("/report.pdf")
async def agent_report_pdf(user: User = Depends(get_current_user)) -> Any:
    """Η έκθεση του πράκτορα σε PDF — ο εμπορικός διευθυντής την προωθεί
    στο αφεντικό του (είναι και εργαλείο πώλησης)."""
    from datetime import datetime, timedelta, timezone

    from fastapi.responses import Response

    from backend.core.agent import agent_events as ae
    from backend.core.agent import predictions as preds
    from backend.db.mongo import get_db

    await ae.ensure_indexes()
    await preds.ensure_indexes()
    db = get_db()
    since = datetime.now(timezone.utc) - timedelta(days=30)
    events = (
        await db[ae.COLLECTION]
        .find({"user_id": user.id, "created_at": {"$gte": since}})
        .sort("created_at", 1)
        .to_list(None)
    )
    my_predictions = (
        await db[preds.COLLECTION]
        .find({"user_id": user.id})
        .sort("created_at", -1)
        .to_list(None)
    )

    LEVEL_TITLES = {"observation": "Ενημέρωση", "context": "Πλαίσιο", "hypothesis": "Πρόβλεψη"}

    def _esc(s: Any) -> str:
        return (
            str(s or "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    rows = []
    for ev in events:
        lvl = ev.get("level") if ev.get("level") in LEVEL_TITLES else "observation"
        color = {"observation": "#2563eb", "context": "#64748b", "hypothesis": "#d97706"}[lvl]
        evidence = ""
        for e in ev.get("evidence") or []:
            if e.get("type") == "adam":
                evidence += f"ΑΔΑΜ {_esc(e.get('ref'))} · "
            elif e.get("type") == "url":
                evidence += f"πηγή: {_esc(e.get('ref'))} · "
        conf = ""
        if ev.get("confidence") is not None:
            conf = f" · βεβαιότητα {round(ev['confidence'] * 100)}%"
        horizon = f" · ορίζοντας {ev['horizon_days']} ημέρες" if ev.get("horizon_days") else ""
        when = ev.get("created_at").strftime("%d/%m/%Y %H:%M") if ev.get("created_at") else ""
        rows.append(
            f'<div style="border-left:4px solid {color}; padding:8px 14px; margin:6px 0;">'
            f'<div style="font-size:10px; font-weight:800; color:{color}; letter-spacing:.5px;">'
            f'{LEVEL_TITLES[lvl]}{conf}{horizon} · {when}</div>'
            f'<div style="font-size:13px; color:#0f172a; margin-top:4px;">{_esc(ev.get("text"))}</div>'
            f'<div style="font-size:10px; color:#6366f1; margin-top:3px;">{evidence}</div>'
            f"</div>"
        )

    pred_rows = ""
    for p in my_predictions:
        status = "—"
        if p.get("outcome") is True:
            status = "✓ επιβεβαιώθηκε"
        elif p.get("outcome") is False:
            status = "✗ αστοχία"
        brier = f" · Brier {p['brier_score']}" if p.get("brier_score") is not None else ""
        pred_rows += (
            f'<div style="border-left:4px solid #d97706; padding:8px 14px; margin:6px 0;">'
            f'<div style="font-size:10px; font-weight:800; color:#d97706;">ΠΡΟΒΛΕΨΗ · '
            f'βεβαιότητα {round(float(p.get("probability") or 0) * 100)}% · ορίζοντας {p.get("horizon_days")} μέρες '
            f'· {status}{brier}</div>'
            f'<div style="font-size:13px; color:#0f172a; margin-top:4px;">{_esc(p.get("statement"))}</div>'
            f"</div>"
        )

    html = f"""<!DOCTYPE html>
<html lang="el"><head><meta charset="utf-8"><title>Έκθεση Πράκτορα</title></head>
<body style="font-family: DejaVu Sans, sans-serif; color:#0f172a; margin:40px;">
  <div style="display:flex; justify-content:space-between; align-items:center; border-bottom:2px solid #0f172a; padding-bottom:10px;">
    <div>
      <div style="font-size:22px; font-weight:800;">🤖 Πράκτορας Πελάτη — Έκθεση</div>
      <div style="font-size:12px; color:#64748b;">{_esc(user.company_name or '')} · {datetime.now(timezone.utc).strftime('%d/%m/%Y')}</div>
    </div>
    <div style="font-size:14px; font-weight:800; color:#6366f1;">TenderSense</div>
  </div>
  <div style="font-size:11px; color:#94a3b8; margin:10px 0 16px;">
    Επίπεδα πρότασης: <b style="color:#2563eb">Ενημέρωση</b> (μετρημένο από τα δεδομένα μας) ·
    <b style="color:#64748b">Πλαίσιο</b> (εξωτερική πηγή) · <b style="color:#d97706">Πρόβλεψη</b> (υπόθεση με ορίζοντα &amp; βεβαιότητα).
  </div>
  {''.join(rows) if rows else '<p style="color:#64748b;">Δεν υπάρχουν ενημερώσεις για το διάστημα αυτό — ο πράκτορας μιλάει μόνο όταν έχει κάτι να πει.</p>'}
  {f'<div style="margin-top:22px; font-size:16px; font-weight:800;">🔮 Οι προβλέψεις σου</div>{pred_rows}' if pred_rows else ''}
  <div style="margin-top:26px; padding-top:10px; border-top:1px solid #e2e8f0; font-size:9px; color:#94a3b8;">
    Πηγή δεδομένων: ΚΗΜΔΗΣ Open Data (CC BY 4.0) · FRED (St. Louis Fed) · UCDP (Uppsala). Οι προβλέψεις καταγράφονται και βαθμολογούνται δημόσια (Brier score).
  </div>
</body></html>"""

    try:
        from weasyprint import HTML

        pdf = HTML(string=html).write_pdf()
    except Exception as exc:  # noqa: BLE001
        from fastapi import HTTPException

        raise HTTPException(status_code=500, detail=f"PDF generation failed: {exc}")
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="tendersense-ekthesi.pdf"'},
    )


# ── Command Center: Opportunity Twin + Win Plans ─────────────────────────

class WinPlanPayload(BaseModel):
    title: str
    tender_id: str | None = None
    tender_title: str | None = None
    actions: list[dict[str, Any]]


class ActionStatusPayload(BaseModel):
    status: str


@router.get("/opportunity-twin")
async def opportunity_twin(
    tender_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Opportunity Twin για έναν διαγωνισμό (Command Center, Live Twin στήλη)."""
    from bson import ObjectId

    from backend.core.agent.opportunity_twin import build_opportunity_twin

    if not ObjectId.is_valid(tender_id):
        raise HTTPException(status_code=400, detail="invalid tender_id")
    result = await build_opportunity_twin(user.id, ObjectId(tender_id))
    return result


@router.get("/win-plans")
async def list_win_plans(
    include_done: bool = True,
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    from backend.core.agent.win_plan import list_win_plans as _list

    await _ensure_action_indexes()
    return await _list(user.id, include_done=include_done)


@router.post("/win-plans")
async def create_win_plan(
    payload: WinPlanPayload,
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    from bson import ObjectId

    from backend.core.agent.win_plan import create_win_plan as _create

    tid = None
    if payload.tender_id:
        if not ObjectId.is_valid(payload.tender_id):
            raise HTTPException(status_code=400, detail="invalid tender_id")
        tid = ObjectId(payload.tender_id)
    await _ensure_action_indexes()
    result = await _create(
        user_id=user.id, title=payload.title, actions=payload.actions,
        tender_id=tid, tender_title=payload.tender_title,
    )
    return result


@router.post("/win-plans/{action_id}/status")
async def update_action_status(
    action_id: str,
    payload: ActionStatusPayload,
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    from bson import ObjectId

    from backend.core.agent.win_plan import update_action_status as _update

    if not ObjectId.is_valid(action_id):
        raise HTTPException(status_code=400, detail="invalid action_id")
    result = await _update(user.id, action_id, payload.status)
    if "error" in result:
        raise HTTPException(status_code=404 if result["error"] == "Action not found" else 400,
                            detail=result["error"])
    return result


async def _ensure_action_indexes() -> None:
    from backend.core.agent.win_plan import ensure_indexes

    await ensure_indexes()


class EconomicsPayload(BaseModel):
    margin_pct: float | None = None
    bid_cost_pct: float | None = None
    financing_rate_pct: float | None = None
    execution_risk_pct: float | None = None


def _filter_ted_by_roots(ted: list[dict[str, Any]], roots: list[str]) -> list[dict[str, Any]]:
    """ΚΟΙΝΟ domain φίλτρο TED (radar + pre_tender_feed — ίδια σημασιολογία).

    Με roots: ΜΟΝΟ notices που έχουν CPV εντός των roots — χωρίς CPV
    δεν κρίνονται σχετικά (τίμια: δεν βαφτίζουμε άγνωστο ως σχετικό).
    Χωρίς roots (νέος χρήστης): τα πάντα — ο matcher τα κρίνει.
    """
    if not roots:
        return ted
    root2 = {str(r)[:2] for r in roots if len(str(r)) >= 2}
    if not root2:
        return ted
    return [
        t for t in ted
        if (t.get("cpv_codes") or [])
        and any((c or "")[:2] in root2 for c in (t.get("cpv_codes") or []))
    ]


@router.get("/pre-tender-feed")
async def pre_tender_feed(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Συνδυαστικό feed: προσκλήσεις ΕΣΠΑ/Ελλάδα 2.0 + Διαύγεια σήματα + TED.

    Το TED φιλτράρεται με το domain (CPV roots) του χρήστη — μόνο ό,τι
    σχετίζεται με το αντικείμενό του.
    """
    from backend.core.crawler.funding_calls import list_funding_calls
    from backend.core.crawler.pre_tender_signals import list_pre_tender_signals
    from backend.core.crawler.ted_crawler import list_ted_notices
    from backend.core.ai.domain_scope import effective_scope

    funding = await list_funding_calls(limit=3)
    signals = await list_pre_tender_signals(limit=3)
    ted = await list_ted_notices(limit=30)
    scope = await effective_scope(user.id)
    roots = sorted(scope.roots)
    ted = _filter_ted_by_roots(ted, roots)
    ted = ted[:3]
    return {"funding": funding, "signals": signals, "ted": ted}

@router.get("/radar")
async def radar_feed(
    sector: str | None = Query(None, description="Κλάδος (π.χ. cybersecurity, medical)"),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """🔮 Pre-Tender Radar — cached 60s/user (το βαρύτερο endpoint: 8s+)."""
    from backend.core.ttl_cache import ttl_get, ttl_set

    cache_key = f"radar:{user.id}:{sector or ''}"
    cached = ttl_get(cache_key)
    if cached is not None:
        return cached
    result = await _radar_feed_inner(sector=sector, user=user)
    ttl_set(cache_key, result, 60)
    return result


async def _radar_feed_inner(
    *,
    sector: str | None,
    user: User,
) -> dict[str, Any]:
    """🔮 Pre-Tender Radar — ΟΛΑ τα σήματα σε μία οθόνη, ανά κλάδο.

    - TED: user-scoped (CPV roots) + σήμανση «Ν μέρες πριν το ΕΣΗΔΗΣ»
    - Σήματα Διαύγειας: σκοπιμότητα/ανάληψη/προγραμματική/διαβούλευση
    - ΕΣΠΑ/Ελλάδα 2.0: προσκλήσεις + εντάξεις
    - Μελλοντικές: recurrence + λήξεις συμβάσεων
    - ΟΛΑ τα sections φιλτράρονται με το domain του χρήστη — ό,τι έχει
      CPV κόβεται με roots, ό,τι έχει μόνο κείμενο ταξινομείται (ICT
      taxonomy). Άσχετο αντικείμενο ΔΕΝ γεμίζει το ραντάρ.
    """
    from backend.core.agent.future_opportunities import list_future_opportunities
    from backend.core.ai.domain_lexicons import (
        classify_domain_text,
        classify_other_domain,
        cpv_roots_in_text,
        lexicons_for_roots,
    )
    from backend.core.ai.domain_scope import effective_scope
    from backend.core.ai.ict_taxonomy import ICT_SECTORS, classify_ict_sectors
    from backend.core.crawler.funding_calls import list_funding_calls
    from backend.core.crawler.pre_tender_signals import list_pre_tender_signals
    from backend.core.crawler.ted_crawler import list_ted_notices
    from backend.core.crawler.ted_lead_time import compute_ted_lead_time

    scope = await effective_scope(user.id)
    roots = sorted(scope.roots)
    root_set = set(scope.roots)
    # ICT χρήστης (hardware Ή software) — ΜΙΑ πηγή αλήθειας.
    is_ict = scope.is_ict
    ict_roots: set[str] = set()
    for _slug, (_kws, prefixes) in ICT_SECTORS.items():
        for p in prefixes:
            ict_roots.add(str(p)[:2])
    user_lexicons = lexicons_for_roots(root_set)

    def _user_relevant(item: dict[str, Any], text_fields: tuple[str, ...]) -> bool | None:
        """Σχετικότητα για ΟΛΑ τα domains: True=τεκμηριωμένα σχετικό,
        False=τεκμηριωμένα ΑΣΧΕΤΟ (κόβεται), None=αποχή (μένει, στο τέλος).

        ΣΕΙΡΑ ΑΠΟΔΕΙΞΕΩΝ: CPV → απόφαση· ΞΕΝΟ domain keyword → False ΠΡΙΝ
        από το δικό-domain ICT check (ιατρικό κείμενο με τη λέξη «μελέτη»
        ΔΕΝ είναι ICT)· δικό domain → True· τίποτα → αποχή.
        """
        text = " ".join(str(item.get(k) or "") for k in text_fields)
        cpvs = [str(c) for c in (item.get("cpv_codes") or []) if c]
        found = {c[:2] for c in cpvs} | cpv_roots_in_text(text)
        if found:
            return bool(found & root_set)
        if classify_other_domain(text, root_set):
            return False
        if is_ict and classify_ict_sectors(text, cpvs):
            return True
        if user_lexicons and classify_domain_text(text, user_lexicons):
            return True
        return None

    def _rank_filter(items: list[dict[str, Any]], fields: tuple[str, ...]) -> list[dict[str, Any]]:
        """Σχετικά ΠΡΩΤΑ, αβέβαια (αποχή) ΜΕΤΑ, άσχετα ΚΟΜΜΕΝΑ."""
        relevant = [i for i in items if _user_relevant(i, fields) is True]
        uncertain = [i for i in items if _user_relevant(i, fields) is None]
        return relevant + uncertain

    def _split_relevant(
        items: list[dict[str, Any]], fields: tuple[str, ...]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Χωρίζει σε σχετικά (τεκμηριωμένα) και «λοιπά» (αποχή/άσχετα).

        Για ΟΛΑ τα domains — τα κύρια sections δείχνουν ΜΟΝΟ ό,τι
        τεκμηριωμένα αφορά τον χρήστη· τα υπόλοιπα μπαίνουν στο
        συμπτυγμένο «Λοιπά» (τίμια: χωρίς τεκμήριο ΔΕΝ κρίνουμε,
        αλλά ούτε γεμίζουμε το ραντάρ με θόρυβο).
        """
        relevant: list[dict[str, Any]] = []
        other: list[dict[str, Any]] = []
        for i in items:
            verdict = _user_relevant(i, fields)
            if verdict is True:
                relevant.append(i)
            else:
                other.append(i)
        return relevant, other

    ted = await list_ted_notices(limit=100)
    # ΚΟΙΝΟ domain φίλτρο TED (ίδιο με το pre-tender-feed)
    ted = _filter_ted_by_roots(ted, roots)
    if sector:
        ted = [t for t in ted if sector in (t.get("sectors") or [])]

    lead_time = await compute_ted_lead_time()

    signals = await list_pre_tender_signals(limit=40)
    funding = await list_funding_calls(limit=40)
    if sector:
        signals = [s for s in signals if sector in (s.get("sectors") or [])]
        funding = [f for f in funding if sector in (f.get("sectors") or [])]

    # ── Unified Relevance Gate: ντετερμινιστικό → AI με κατάλογο+CPV ──
    # Ο κατάλογος/CPV του χρήστη κρίνει «πόσο σχετικό» είναι κάθε στοιχείο.
    # Τα μη σχετικά/αβέβαια πάνε στο συμπτυγμένο «Λοιπά» — ποτέ στα κύρια.
    from backend.core.ai.relevance_gate import gate_items_for_user

    other: dict[str, Any] = {}
    (signals, signals_other), (funding, funding_other) = await asyncio.gather(
        gate_items_for_user(user.id, signals, namespace="signal",
                            text_keys=("subject", "enriched_text", "organization"),
                            max_ai=12),
        gate_items_for_user(user.id, funding, namespace="funding",
                            text_keys=("subject", "enriched_text", "organization"),
                            max_ai=12),
    )
    other["signals"] = signals_other
    other["funding"] = funding_other
    future = await list_future_opportunities(user.id, months=12, limit=12)
    future_items = future.get("items") or []
    if future_items:
        _fut_rel, _fut_other = await gate_items_for_user(
            user.id, future_items[:12], namespace="future",
            text_keys=("title", "authority"), max_ai=8)
        future["items"] = _fut_rel

    from backend.core.crawler.deliberations import list_deliberations

    deliberations = await list_deliberations(limit=12)
    if sector:
        deliberations = [d for d in deliberations if sector in (d.get("sectors") or [])]

    from backend.core.crawler.site_watch import list_site_watch

    sites = await list_site_watch(limit=10)
    if sector:
        sites = [s for s in sites if sector in (s.get("sectors") or [])]

    (deliberations, deliberations_other), (sites, sites_other) = await asyncio.gather(
        gate_items_for_user(user.id, deliberations, namespace="deliberation",
                            text_keys=("title", "authority"), max_ai=10),
        gate_items_for_user(user.id, sites, namespace="site",
                            text_keys=("title", "url"), max_ai=8),
    )
    other["deliberations"] = deliberations_other
    other["sites"] = sites_other

    # TED: AI επιβεβαίωση στα 12 κορυφαία (μετά το ντετερμινιστικό CPV φίλτρο)
    ted_rel, _ted_other = await gate_items_for_user(
        user.id, ted[:12], namespace="ted", text_keys=("title",), max_ai=12)
    ted = (ted_rel or ted)[:3]

    # Γράφος έργου: μισές αλυσίδες πρώτα (χρηματοδοτήθηκαν, δεν προκηρύχθηκαν)
    from backend.core.agent.project_graph import list_projects as _list_projects

    pr = await _list_projects(limit=200)
    all_projects = pr.get("items") or []
    if roots:
        all_projects, projects_other = _split_relevant(all_projects, ("canonical_title",))
        other["projects"] = projects_other
    half = [p for p in all_projects
            if "tendered" not in [s.get("stage") for s in (p.get("stage_history") or [])]]
    closed = [p for p in all_projects
              if "tendered" in [s.get("stage") for s in (p.get("stage_history") or [])]]
    # Κλειστές αλυσίδες ΜΕ contracts (ζωή μετά την προκήρυξη) ΠΡΩΤΑ —
    # η πιο πρόσφατη εξέλιξη του έργου φαίνεται άμεσα. (stable sort —
    # η υπόλοιπη σειρά μένει η χρονολογική του γράφου.)
    closed.sort(key=lambda p: 0 if p.get("contracts") else 1)
    projects = (half[:8] + closed[:4])

    # Future Tender Twins — τα πιο «γεμάτα» πρώτα (μη-abstained budget)
    from backend.core.agent.future_twin.service import list_twins as _list_twins

    # ΠΡΟΣΟΧΗ: ΟΧΙ limit=100! Το list_twins sortάρει updated_at desc και το
    # refresh_all_twins «αγγίζει» μόνο όσα έργα σαρώθηκαν πρόσφατα → τα ΜΙΣΑ
    # ICT twins (ικανοί CPV στα roots του χρήστη!) έμεναν έξω από το πρώτο 100
    # και δεν έφταναν ΠΟΤΕ στο gate (incident Nova: το section εξαφανίστηκε!).
    td = await _list_twins(status="ACTIVE", limit=1000)
    all_twins = td.get("items") or []
    twins_with_forecast = sorted(
        [t for t in all_twins
         if not (t.get("fields") or {}).get("budget", {}).get("abstained", True)],
        key=lambda t: -t.get("overall_confidence") or 0,
    )
    twins = (twins_with_forecast + all_twins)[:8]
    # Domain φίλτρο twins: ΚΥΡΙΑ = ΜΟΝΟ τεκμηριωμένα σχετικά
    # (ΜΗ-abstained CPV εντός των ranking roots). Τα abstained (δεν ξέρουμε
    # ακόμα το αντικείμενο) και τα ξένα πάνε στο συμπτυγμένο «Λοιπά» —
    # έτσι ο ICT χρήστης δεν βλέπει «ακτινίδια/ΠΑΑ» ως κύρια πρόβλεψη.
    CORE_ICT_ROOTS = {"30", "31", "32", "48", "64", "71", "72", "79"}
    ranking_roots = (root_set & CORE_ICT_ROOTS) if is_ict else root_set
    if ranking_roots:
        def _twin_rank(t: dict[str, Any]) -> tuple[int, float]:
            f = (t.get("fields") or {}).get("cpv_families") or {}
            if f.get("abstained", True):
                return (1, -(t.get("overall_confidence") or 0))
            tr = {str(c)[:2] for c in (f.get("value") or []) if c}
            if tr & ranking_roots:
                return (0, -(t.get("overall_confidence") or 0))
            return (2, -(t.get("overall_confidence") or 0))

        candidate_order = sorted(all_twins, key=_twin_rank)
    else:
        candidate_order = twins_with_forecast + all_twins

    # Dedupe (το candidate_order μπορεί να περιέχει τα ίδια twins 2×).
    _seen_keys: set[str] = set()
    ranked_twins = []
    for t in candidate_order:
        k = str(t.get("key") or "")
        if k in _seen_keys:
            continue
        _seen_keys.add(k)
        ranked_twins.append(t)

    # AI relevance gate — Ο ΚΑΤΑΛΟΓΟΣ κρίνει (όχι μόνο τα CPV roots).
    # Δεξαμενή: ΠΡΩΤΑ όσα έχουν ΗΔΗ κρίση «σχετικό» στο verdict store
    # (ο χρήστης τα είδε — το refresh των twins δεν πρέπει να τα εξαφανίζει·
    # το filter επανα-επικυρώνει με fingerprint!), μετά τα υπόλοιπα κατά
    # σειρά προτεραιότητας. Cache ανά (user, twin, fingerprint).
    from backend.core.agent.future_twin.relevance import (
        filter_twins_for_user,
        relevance_first_pool,
    )

    GATE_POOL = 40  # 2 LLM batches (BATCH=20) — φραγή κόστους
    gate_pool = await relevance_first_pool(user.id, ranked_twins, size=GATE_POOL)
    twins_rel, twins_irr = await filter_twins_for_user(user.id, gate_pool)
    twins = twins_rel[:8]
    twin_other = twins_irr + ranked_twins[GATE_POOL:]

    # 🧬 Ζωή μετά την προκήρυξη — δικό του query, ανεξάρτητο από το ranking
    # του γράφου (παλιά έργα με πρόσφατη σύμβαση πρέπει να φαίνονται).
    from backend.core.agent.project_graph import list_lifecycle_projects as _list_lifecycle

    ld = await _list_lifecycle(limit=50)
    lifecycle_all = ld.get("items") or []
    if roots:
        lifecycle_all, _lifecycle_other = _split_relevant(
            lifecycle_all, ("canonical_title",))
    lifecycle = [p for p in lifecycle_all if p.get("contracts")][:6]

    return {
        "ted": ted[:15],
        "signals": signals[:15],
        "deliberations": deliberations,
        "funding": funding[:15],
        "future": future.get("items") or [],
        "future_note": future.get("note") or "",
        "sites": sites,
        "projects": projects,
        "twins": twins,
        "lifecycle": lifecycle,
        "other": {
            "signals": other.get("signals", [])[:20],
            "funding": other.get("funding", [])[:20],
            "deliberations": other.get("deliberations", [])[:20],
            "sites": other.get("sites", [])[:20],
            "projects": other.get("projects", [])[:20],
            "twins": twin_other[:20],
            "counts": {
                "signals": len(other.get("signals", [])),
                "funding": len(other.get("funding", [])),
                "deliberations": len(other.get("deliberations", [])),
                "sites": len(other.get("sites", [])),
                "projects": len(other.get("projects", [])),
                "twins": len(twin_other),
            },
        },
        "projects_note": (
            f"{pr.get('total') or 0} έργα στον γράφο · {len(half)} χρηματοδοτήθηκαν "
            f"και δεν προκηρύχθηκαν ακόμα · {len(closed)} κλειστές αλυσίδες. "
            "Οι συνδέσεις είναι ντετερμινιστικές (κωδικοί ΟΠΣ/ΣΑΕ/ΑΔΑ) — confidence 1.0."
        ),
        "scope_roots": roots,
        "lead_time": lead_time,
        "note": (
            "Το TED δημοσιεύει τις προκηρύξεις ΠΡΙΝ τα εθνικά portals — κάθε "
            "ειδοποίηση εδώ είναι ενδεχόμενο early-warning για το ΕΣΗΔΗΣ."
        ),
    }


@router.get("/future-opportunities")
async def future_opportunities(
    months: int = Query(default=12, ge=1, le=24),
    limit: int = Query(default=12, ge=1, le=50),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Pre-tender ευκαιρίες ΠΡΙΝ δημοσιευθούν (recurrence + λήξεις συμβάσεων)."""
    from backend.core.agent.future_opportunities import list_future_opportunities

    return await list_future_opportunities(user.id, months=months, limit=limit)


@router.get("/projects")
async def project_graph(
    limit: int = Query(default=50, ge=1, le=200),
    stage: str | None = Query(None, description="Φίλτρο σταδίου (π.χ. included, tendered)"),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Γράφος έργου — συνδεδεμένα έργα (χρηματοδότηση → διαγωνισμός).

    Ντετερμινιστικές συνδέσεις με κωδικούς ΟΠΣ/ΣΑΕ/ΑΔΑ/ΑΔΑΜ (confidence 1.0).
    Κάθε έργο: κανονικός τίτλος, φορείς, κωδικοί, stage_history με πηγή
    και ημερομηνία κάθε σταδίου.
    """
    from backend.core.agent.project_graph import list_projects

    return await list_projects(limit=limit, stage=stage)


@router.get("/twins")
async def future_twins(
    limit: int = Query(default=30, ge=1, le=100),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Future Tender Twins — προβλεπόμενοι διαγωνισμοί πριν τη δημοσίευση.

    Ταξινομημένα με AI relevance gate: πρώτα ό,τι κρίθηκε σχετικό με τον
    ΚΑΤΑΛΟΓΟ του χρήστη (cache ανά twin), μετά τα λοιπά.
    ΠΡΟΣΟΧΗ: όχι limit στο fetch — το updated_at ordering «έκοβε» μισά
    twins (incident Nova: τα ICT twins έμεναν έξω από το πρώτο 100!).
    """
    from backend.core.agent.future_twin.service import list_twins
    from backend.core.agent.future_twin.relevance import (
        filter_twins_for_user,
        relevance_first_pool,
    )

    td = await list_twins(status="ACTIVE", limit=1000)
    items = td.get("items") or []
    pool = await relevance_first_pool(user.id, items, size=max(limit, 60))
    rel, irr = await filter_twins_for_user(user.id, pool)
    return {"items": (rel + irr)[:limit], "relevant_count": len(rel),
            "total": td.get("total")}


@router.get("/twins/health")
async def twins_health(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Ο σφυγμός της αλυσίδας δεδομένων — για να βλέπεις ότι ΜΑΖΕΥΟΥΜΕ."""
    from backend.db.mongo import get_db

    db = get_db()
    transitions = await db["project_transitions"].find(
        {"from_stage": "included", "to_stage": "tendered"}).to_list(100_000)
    closed = len(transitions)
    twins = await db["future_twins"].count_documents({"status": "ACTIVE"})
    with_budget = await db["future_twins"].count_documents(
        {"status": "ACTIVE", "fields.budget.abstained": False})
    with_cpv = await db["future_twins"].count_documents(
        {"status": "ACTIVE", "fields.cpv_families.abstained": False})
    with_window = await db["future_twins"].count_documents(
        {"status": "ACTIVE", "fields.publication_window.abstained": False})
    return {
        "identifiers": await db["document_identifiers"].count_documents({}),
        "projects": await db["projects"].count_documents({}),
        "closed_chains": closed,
        "twins": twins,
        "twins_with_budget": with_budget,
        "twins_with_cpv": with_cpv,
        "twins_with_window": with_window,
        "note": (
            "Τα πεδία γεμίζουν όσο κλείνουν αλυσίδες. Ο κύκλος συλλογής τρέχει "
            "κάθε 30 λεπτά (graph_cycle) + ημερήσιοι sweeps 06:00-07:00."
        ),
    }


@router.get("/twins/report")
async def twins_report(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Enterprise έκθεση — το χαρτοφυλάκιο των Future Twins (HTML-ready)."""
    from backend.core.agent.future_twin.service import list_twins

    d = await list_twins(status="ACTIVE", limit=100)
    items = d["items"]
    with_budget = [t for t in items
                   if not (t.get("fields") or {}).get("budget", {}).get("abstained", True)]
    abstained = [t for t in items
                 if (t.get("fields") or {}).get("budget", {}).get("abstained", True)]
    return {
        "total_twins": d["total"],
        "with_forecast": len(with_budget),
        "abstained": len(abstained),
        "top": [
            {
                "key": t["key"],
                "title": (t.get("project_title") or "")[:140],
                "authority": t.get("authority"),
                "overall_confidence": t.get("overall_confidence"),
                "budget": (t.get("fields") or {}).get("budget", {}).get("value"),
                "publication_window": (t.get("fields") or {}).get("publication_window", {}).get("value"),
                "abstention_reasons": t.get("abstention_reasons") or [],
            }
            for t in with_budget[:20]
        ],
        "note": (
            "Κάθε twin φέρει evidence και abstention. Όπου το δείγμα δεν "
            "αντέχει (n<10), το σύστημα απέχει ρητά — ποτέ εικασία."
        ),
    }


@router.get("/twins/{project_key}")
async def future_twin(
    project_key: str,
    refresh: bool = Query(False, description="Ξαναγέννησε το twin τώρα"),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Το twin ενός έργου — παράγεται αν δεν υπάρχει (deterministic, cached)."""
    from fastapi import HTTPException

    from backend.core.agent.future_twin.service import generate_twin, get_twin

    if refresh:
        await generate_twin(project_key, force=True)
    twin = await get_twin(project_key)
    if not twin:
        await generate_twin(project_key)
        twin = await get_twin(project_key)
    if not twin:
        raise HTTPException(status_code=404, detail=f"twin {project_key} δεν μπόρεσε να παραχθεί")
    return twin


@router.get("/twins/{project_key}/analysis")
async def future_twin_analysis(
    project_key: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Capability Compiler: twin vs κατάλογος/ιστορικό σου → κενά + ετοιμότητα."""
    from backend.core.agent.future_twin.capability import analyze_twin_for_user
    from backend.core.agent.future_twin.service import get_twin

    twin = await get_twin(project_key)
    if not twin:
        from backend.core.agent.future_twin.service import generate_twin

        await generate_twin(project_key)
    return await analyze_twin_for_user(project_key, user.id)


@router.get("/twins/{project_key}/resolution")
async def future_twin_resolution(
    project_key: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Η επίλυση του twin — τι προέβλεψε vs τι δημοσιεύτηκε πραγματικά."""
    from backend.db.mongo import get_db

    db = get_db()
    d = await db["forecast_resolutions"].find_one({"twin_key": project_key})
    if not d:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="δεν έχει επιλυθεί ακόμα")
    d.pop("_id", None)
    if isinstance(d.get("resolved_at"), datetime):
        d["resolved_at"] = d["resolved_at"].isoformat()
    return d


@router.post("/twins/{project_key}/action-plan")
async def future_twin_action_plan(
    project_key: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Capability Action Plan: τα gaps γίνονται PROPOSED δράσεις με deadline."""
    from backend.core.agent.future_twin.actions import build_action_plan

    return await build_action_plan(user.id, project_key)


@router.post("/actions/{action_id}/approve")
async def approve_action(
    action_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Ανθρώπινη έγκριση δράσης: proposed → pending (ενεργή)."""
    from backend.core.agent.future_twin.actions import approve_action as _approve

    return await _approve(user.id, action_id)


@router.post("/portfolio/run")
async def portfolio_run(
    payload: dict[str, Any] | None = None,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Portfolio Brain — ντετερμινιστική βελτιστοποίηση χαρτοφυλακίου."""
    from backend.core.agent.future_twin.portfolio import run_portfolio_optimizer

    payload = payload or {}
    return await run_portfolio_optimizer(
        user.id,
        prep_budget_eur=payload.get("prep_budget_eur"),
        max_bids=int(payload.get("max_bids") or 10),
    )


@router.get("/transitions")
async def transition_stats(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Πίνακας μεταβάσεων — μετρημένες διάρκειες σταδίων (διάμεσος, P25-P75, n)."""
    from backend.core.agent.transitions import transition_stats as _stats

    return await _stats()


@router.get("/publication-probability")
async def publication_probability(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """P(προκήρυξη) με αρνητικά δείγματα — ο παρονομαστής που δεν έχει κανείς."""
    from backend.core.agent.transitions import publication_probability

    return await publication_probability()


@router.get("/publication-forecast")
async def publication_forecast(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Αναμενόμενες προκηρύξεις για μισές αλυσίδες (με n και μέθοδο)."""
    from backend.core.agent.transitions import forecast_publications

    return await forecast_publications()


@router.get("/review-queue")
async def review_queue(
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Ουρά ανθρώπινου ελέγχου — αβέβαια ζεύγη εγγράφου↔έργου (0.60-0.80)."""
    from backend.db.mongo import get_db

    db = get_db()
    items = await db["project_review_queue"].find({"status": "pending"}).sort("score", -1).limit(limit).to_list(limit)
    for it in items:
        it.pop("_id", None)
    return {"items": items, "total": await db["project_review_queue"].count_documents({"status": "pending"})}


@router.post("/review-queue/decide")
async def review_queue_decide(
    payload: dict[str, Any],
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Ανθρώπινη απόφαση: confirm (σύνδεση) ή reject (όχι σύνδεση).

    Κάθε απόφαση είναι εκπαιδευτικό δείγμα — μέρος της τάφρου.
    """
    from backend.db.mongo import get_db

    db = get_db()
    source = payload.get("source")
    source_id = payload.get("source_id")
    project_key = payload.get("project_key")
    decision = payload.get("decision")
    if decision not in ("confirm", "reject") or not source or not source_id or not project_key:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="απαιτείται source, source_id, project_key, decision (confirm|reject)")
    item = await db["project_review_queue"].find_one(
        {"source": source, "source_id": source_id, "project_key": project_key})
    if not item:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="δεν βρέθηκε το ζεύγος")
    if decision == "confirm":
        # σύνδεση: πάρε το doc και πρόσθεσε το στάδιο στο project
        doc = await db[source].find_one({"_id": _oid(item["source_id"])})
        if doc:
            from datetime import datetime as _dt

            from backend.core.agent.project_graph import _stage_for_source

            stage = _stage_for_source(source, doc)
            date = doc.get("published_at") or doc.get("issue_date")
            await db["projects"].update_one(
                {"key": project_key},
                {"$push": {"stage_history": {
                    "stage": stage, "date": date, "source": source,
                    "source_id": item["source_id"],
                    "title": (doc.get("title") or doc.get("subject") or "")[:300],
                    "confidence": 1.0,  # ανθρώπινα επιβεβαιωμένο
                }}},
            )
    await db["project_review_queue"].update_one(
        {"_id": item["_id"]},
        {"$set": {"status": "confirmed" if decision == "confirm" else "rejected",
                  "decided_at": _now()}},
    )
    return {"ok": True, "decision": decision}


class SimulatePayload(BaseModel):
    tender_id: str
    price_discount_pct: float | None = None
    add_certification: bool | None = None
    partner: bool | None = None
    delivery_days: int | None = None


@router.post("/simulate")
async def simulate_win(
    payload: SimulatePayload,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    from bson import ObjectId

    from backend.core.agent.win_simulator import simulate_win_scenarios

    if not ObjectId.is_valid(payload.tender_id):
        raise HTTPException(status_code=400, detail="invalid tender_id")
    return await simulate_win_scenarios(
        user.id,
        ObjectId(payload.tender_id),
        price_discount_pct=payload.price_discount_pct or 0.0,
        add_certification=bool(payload.add_certification),
        partner=bool(payload.partner),
        delivery_days=payload.delivery_days,
    )


class SupplierProfilePayload(BaseModel):
    staff_count: int | None = None
    years_in_public_procurement: int | None = None
    capacity_note: str | None = None
    financing_note: str | None = None
    kad_codes: list[str] | str | None = None
    regions: list[str] | None = None
    vat_number: str | None = None
    max_contract_eur: float | None = None
    declared_wins: int | None = None
    declared_bids: int | None = None


@router.get("/supplier-profile")
async def get_supplier_profile(user: User = Depends(get_current_user)) -> dict[str, Any]:
    from backend.core.agent.supplier_twin import _declared_profile

    out = await _declared_profile(user.id)
    # Merge: αν το ΑΦΜ λείπει από το declared profile, δείξε αυτό του user
    # (single source of truth στο users.vat_number).
    if not out.get("vat_number") and getattr(user, "vat_number", None):
        out["vat_number"] = user.vat_number
        out["vat_number_declared"] = True
    return out


@router.put("/supplier-profile")
async def put_supplier_profile(
    payload: SupplierProfilePayload,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    from datetime import datetime, timezone

    from backend.core.agent.supplier_twin import update_declared_profile
    from backend.core.company_bi.vat_flow import (
        is_valid_greek_vat,
        normalize_vat,
        schedule_vat_harvest,
    )

    fields = payload.model_dump(exclude_none=True)
    vat = normalize_vat(fields.get("vat_number"))
    if fields.get("vat_number") is not None and vat is not None:
        if not is_valid_greek_vat(vat):
            raise HTTPException(
                status_code=400,
                detail="Το ΑΦΜ δεν είναι έγκυρο ελληνικό ΑΦΜ (9 ψηφία, έλεγχος ψηφίου).",
            )
        fields["vat_number"] = vat

    out = await update_declared_profile(user.id, fields)

    # Single source of truth: γράφουμε και στο users.vat_number — εκεί στηρίζονται
    # awards/auto-outcomes/consultant. Σε αλλαγή: cache invalidation + harvest.
    if vat:
        from backend.db.mongo import get_db

        db = get_db()
        old = normalize_vat(getattr(user, "vat_number", None))
        await db["users"].update_one(
            {"_id": user.id},
            {"$set": {"vat_number": vat, "updated_at": datetime.now(timezone.utc)}},
        )
        if old != vat:
            from backend.api.company_bi import invalidate_awards_cache

            invalidate_awards_cache(user.id)
            schedule_vat_harvest(user.id, vat)
    return out


@router.get("/economics")
async def get_economics(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Τα οικονομικά του προμηθευτή (user-input) — ποτέ εφεύρεση defaults."""
    from backend.db.repositories.supplier_economics_repo import ensure_indexes, get_economics as _get

    await ensure_indexes()
    return await _get(user.id)


@router.put("/economics")
async def put_economics(
    payload: EconomicsPayload,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.db.repositories.supplier_economics_repo import ensure_indexes, upsert_economics

    await ensure_indexes()
    return await upsert_economics(user.id, payload.model_dump(exclude_none=True))
