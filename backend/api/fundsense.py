"""FundSense API — beta: admin ή pilot orgs (`fundsense_beta` flag).

Admin impersonation για QA/pilot: `?as_user=email` σε `/twin` & `/eligibility`
(ΜΟΝΟ admin — αλλιώς 403, για προστασία δεδομένων).
Κάθε κλήση καταγράφεται στο engagement telemetry (kind=fundsense_*) ώστε τα
kill criteria του pilot να είναι μετρήσιμα.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from loguru import logger
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.deps import require_fundsense_beta
from backend.models.user import User
from backend.core.fundsense.assistant import AssistantAsk
from backend.core.fundsense.compiler import CompileRequest
from backend.core.fundsense.institutions import InstitutionUpsert
from backend.core.fundsense.outcomes import OutcomeIn
from backend.core.fundsense.projects import ProjectTwinCreate, ProjectTwinPatch

router = APIRouter(prefix="/api/fundsense", tags=["fundsense"])


async def _target_user_id(user: User, as_user: str | None) -> Any:
    """Πάντα ο ΤΡΕΧΩΝ χρήστης.

    Το παλιό admin ?as_user=email αφαιρέθηκε (corporate isolation): για
    support χρησιμοποίησε το audited POST /api/admin/impersonate/{user_id}.
    """
    if as_user:
        raise HTTPException(
            status_code=403,
            detail="as_user disabled — use audited admin impersonation.")
    return user.id


async def _track(user: User, kind: str, **meta: Any) -> None:
    from backend.core import engagement

    await engagement.record(user.id, f"fundsense_{kind}", meta=meta or None)


_LANG_Q = Query("el", pattern="^(el|en)$")


@router.get("/bridge")
async def fundsense_bridge(
    limit: int = Query(100, ge=1, le=500),
    min_amount: float | None = Query(None, ge=0),
    scope: str | None = Query(None, pattern="^(project|call)$"),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Χρηματοδοτημένα έργα → πιθανό παράθυρο προκήρυξης (F2)."""
    from backend.core.fundsense.bridge import load_bridge

    await _track(user, "bridge", scope=scope)
    return await load_bridge(
        get_db(), limit=limit, min_amount=min_amount, scope=scope,
        lang=lang,
    )


@router.get("/opportunities")
async def fundsense_opportunities(
    limit: int = Query(100, ge=1, le=500),
    min_amount: float | None = Query(None, ge=0),
    only_open: bool = Query(False),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Ευκαιρίες χρηματοδότησης (Discover v2) — καθαρό corpus."""
    from backend.core.fundsense.discover import load_opportunities

    await _track(user, "opportunities", only_open=only_open)
    return await load_opportunities(
        get_db(), limit=limit, min_amount=min_amount, only_open=only_open,
    )


@router.get("/twin")
async def fundsense_twin(
    as_user: str | None = Query(None),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Organization Twin: δηλωμένα vs επαληθευμένα (αναθέσεις ΚΗΜΔΗΣ)."""
    from backend.core.fundsense.twin import load_twin

    target = await _target_user_id(user, as_user)
    await _track(user, "twin")
    return await load_twin(get_db(), target)


@router.get("/eligibility")
async def fundsense_eligibility(
    limit: int = Query(100, ge=1, le=500),
    min_amount: float | None = Query(None, ge=0),
    only_open: bool = Query(False),
    as_user: str | None = Query(None),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Ευκαιρίες + αξιολόγηση καταλληλότητας v1 (δομημένα CPV/sectors)."""
    from backend.core.fundsense.discover import load_opportunities
    from backend.core.fundsense.eligibility import annotate_opportunities
    from backend.core.fundsense.twin import load_twin

    db = get_db()
    target = await _target_user_id(user, as_user)
    await _track(user, "eligibility", only_open=only_open)
    twin = await load_twin(db, target)
    opps = await load_opportunities(
        db, limit=500, min_amount=min_amount, only_open=only_open)
    data = annotate_opportunities(opps, twin)
    data["rows"] = data["rows"][:limit]
    return data


@router.get("/overview")
async def fundsense_overview(
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Επισκόπηση FundSense: KPI corpus + επόμενες προθεσμίες + νέα έργα."""
    from backend.core.fundsense.catalog import load_overview

    await _track(user, "overview")
    return await load_overview(get_db())


@router.get("/catalog/opportunities")
async def fundsense_catalog_opportunities(
    status: str | None = Query(
        None, pattern="^(open|forecast|closed|unknown)$"),
    only_open: bool = Query(True),
    min_amount: float | None = Query(None, ge=0),
    source: str | None = Query(None, pattern="^(eu_ft|elidek|cordis)$"),
    search: str | None = Query(None, max_length=120),
    relevant: bool = Query(False),
    as_user: str | None = Query(None),
    limit: int = Query(200, ge=1, le=1000),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Το ΙΔΙΟΚΤΗΤΟ corpus ευκαιριών (fs_opportunities) — όχι funding_calls.

    `relevant=true`: deterministic ταξινομία τίτλου ↔ κλάδοι Twin, με
    abstention (μόνο «match» όταν ζητηθεί φιλτράρισμα).
    """
    from backend.core.fundsense.catalog import load_opportunities
    from backend.core.fundsense.twin import load_twin

    db = get_db()
    twin = None
    if relevant:
        target = await _target_user_id(user, as_user)
        twin = await load_twin(db, target)
    await _track(user, "catalog_opportunities", status=status,
                 relevant=relevant)
    return await load_opportunities(
        db, status=status, only_open=only_open, min_amount=min_amount,
        source=source, search=search, limit=limit, twin=twin,
        relevant_only=relevant, lang=lang)


@router.get("/catalog/funded")
async def fundsense_catalog_funded(
    search: str | None = Query(None, max_length=120),
    limit: int = Query(200, ge=1, le=1000),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Χρηματοδοτημένα έργα ΕΕ (fs_funded_projects, CORDIS)."""
    from backend.core.fundsense.catalog import load_funded

    await _track(user, "catalog_funded")
    return await load_funded(get_db(), search=search, limit=limit, lang=lang)


# ─────────────── Semantic layer (τοπικά embeddings, μηδέν κόστος) ───────────────

@router.get("/semantic/search")
async def fundsense_semantic_search(
    q: str = Query(..., min_length=2, max_length=200),
    kind: str = Query("opportunities", pattern="^(opportunities|funded)$"),
    limit: int = Query(20, ge=1, le=50),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Semantic αναζήτηση — «προσκλήσεις σαν αυτή», με νόημα αντί λέξεις."""
    from backend.core.fundsense.semantic import (
        KIND_FUNDED, KIND_OPPORTUNITY, semantic_search)

    fs_kind = KIND_OPPORTUNITY if kind == "opportunities" else KIND_FUNDED
    rows = await semantic_search(get_db(), kind=fs_kind, query=q, limit=limit)
    await _track(user, "semantic_search", result_kind=kind)
    methodology = (
        "Τα αποτελέσματα προέρχονται από **σημασιολογική ομοιότητα** (τοπικό "
        "πολυγλωσσικό μοντέλο — καμία εξωτερική κλήση). Το score είναι "
        "ομοιότητα, όχι βεβαιότητα· τα deterministic φίλτρα του καταλόγου "
        "δεν αλλάζουν."
        if lang != "en" else
        "Results come from **semantic similarity** (local multilingual model — "
        "no external calls). The score is similarity, not certainty; the "
        "deterministic catalog filters are unchanged."
    )
    return {"rows": rows, "method": "semantic", "methodology": methodology,
            "query": q, "kind": kind}


@router.get("/semantic/similar")
async def fundsense_semantic_similar(
    kind: str = Query("opportunities", pattern="^(opportunities|funded)$"),
    source_id: str = Query(..., min_length=1, max_length=120),
    limit: int = Query(10, ge=1, le=30),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """«Σαν αυτή» — παρόμοιες προσκλήσεις/έργα από το ίδιο corpus."""
    from backend.core.fundsense.semantic import (
        KIND_FUNDED, KIND_OPPORTUNITY, similar_to)

    fs_kind = KIND_OPPORTUNITY if kind == "opportunities" else KIND_FUNDED
    rows = await similar_to(get_db(), kind=fs_kind, source_id=source_id,
                            limit=limit)
    await _track(user, "semantic_similar", result_kind=kind)
    methodology = (
        "Οι «παρόμοιες» προέρχονται από **σημασιολογική ομοιότητα** με το "
        "κείμενο της επιλεγμένης εγγραφής (τοπικό πολυγλωσσικό μοντέλο — "
        "καμία εξωτερική κλήση). Το score είναι ομοιότητα, όχι βεβαιότητα."
    )
    return {"rows": rows, "method": "semantic", "source_id": source_id,
            "kind": kind, "methodology": methodology}


@router.post("/assistant")
async def fundsense_assistant(
    payload: AssistantAsk,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Evidence Assistant — απαντήσεις με παραπομπές [n] ή ρητή άρνηση."""
    from backend.core.fundsense.assistant import answer_question

    result = await answer_question(
        get_db(), question=payload.question, lang=payload.lang,
        kind=payload.kind, web=payload.web, user_id=user.id)
    await _track(user, "assistant", result_kind=payload.kind,
                 web=payload.web,
                 cached=bool(result.get("cached")),
                 limit_reached=bool(result.get("limit_reached")))
    return result


@router.get("/opportunities/{source_id}/brief")
async def fundsense_call_brief(
    source_id: str,
    deep: bool = Query(False),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Call Brief — δομημένα αποσπάσματα από τα επίσημα πεδία της πηγής.

    `deep=true`: βαθιά ανάλυση του επίσημου εγγράφου (PDF/OCR) με δομημένα
    πεδία + αυτούσια quotes.
    """
    from backend.core.fundsense.documents import (
        deep_extract_brief, get_or_build_brief)
    from backend.core.fundsense.semantic import budget_forecast

    if deep:
        brief = await deep_extract_brief(get_db(), source_id)
    else:
        brief = await get_or_build_brief(get_db(), source_id)
    if not brief:
        raise HTTPException(404, "opportunity not found")
    brief["forecast"] = await budget_forecast(get_db(), source_id=source_id)
    await _track(user, "call_brief", deep=deep)
    return brief


@router.get("/opportunities/{source_id}/rules")
async def fundsense_call_rules(
    source_id: str,
    project_id: str | None = Query(None, max_length=32),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Κανόνες επιλεξιμότητας ανά πρόσκληση (deterministic, quote-locked).

    Με `project_id`: αξιολόγηση κατά του Project Twin (κοινοπραξία/TRL/
    προϋπολογισμός). Χωρίς: μόνο δομημένοι/κειμενικοί κανόνες.
    """
    from bson import ObjectId

    from backend.core.fundsense.call_rules import build_call_rules
    from backend.core.fundsense.projects import get_project

    db = get_db()
    opportunity = await db["fs_opportunities"].find_one(
        {"source_id": str(source_id)})
    if not opportunity:
        raise HTTPException(404, "opportunity not found")
    project = None
    if project_id:
        if not ObjectId.is_valid(project_id):
            raise HTTPException(400, "invalid project id")
        project = await get_project(db, user.id, ObjectId(project_id))
        if not project:
            raise HTTPException(404, "project not found")
    data = build_call_rules(opportunity, project)
    await _track(user, "call_rules", project=bool(project))
    return data


@router.get("/opportunities/{source_id}/consortium")
async def fundsense_consortium(
    source_id: str,
    limit: int = Query(8, ge=1, le=20),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Προτεινόμενοι εταίροι από τον γράφο ΚΗΜΔΗΣ (deterministic)."""
    from backend.core.fundsense.consortium import suggest_partners

    db = get_db()
    opportunity = await db["fs_opportunities"].find_one(
        {"source_id": str(source_id)})
    if not opportunity:
        raise HTTPException(404, "opportunity not found")
    data = await suggest_partners(db, opportunity, limit=limit)
    await _track(user, "consortium", limit=limit)
    return data


@router.post("/outcomes")
async def fundsense_record_outcome(
    payload: OutcomeIn,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Καταγραφή outcome: saved/applied/won/lost ή thumbs up/down."""
    from backend.core.fundsense.outcomes import record

    try:
        result = await record(get_db(), user.id, payload)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    await _track(user, "outcome", action=payload.action)
    return result


@router.get("/outcomes")
async def fundsense_list_outcomes(
    source_id: str | None = Query(None, max_length=120),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Οι καταστάσεις outcome του χρήστη (ανά source_id)."""
    from backend.core.fundsense.outcomes import states_for

    states = await states_for(get_db(), user.id, source_id=source_id)
    return {"states": states}


@router.get("/outcomes/analytics")
async def fundsense_outcome_analytics(
    days: int = Query(365, ge=30, le=1825),
    as_user: str | None = Query(None),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Funnel + win rate + χρηματοδότηση + pipeline (deterministic)."""
    from datetime import datetime, timedelta, timezone

    from backend.core.fundsense.outcome_analytics import build_analytics

    db = get_db()
    target = await _target_user_id(user, as_user)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = await db["fs_outcomes"].find(
        {"kind": "state", "user_id": target,
         "updated_at": {"$gte": since}},
        {"_id": 0, "source_id": 1, "state": 1, "created_at": 1,
         "updated_at": 1, "awarded_eur": 1,
         "amount_eur": 1}).to_list(5_000)
    sids = [str(r["source_id"]) for r in rows if r.get("source_id")]
    opps: dict[str, dict[str, Any]] = {}
    if sids:
        cur = db["fs_opportunities"].find(
            {"source_id": {"$in": sids}},
            {"_id": 0, "source_id": 1, "program": 1, "source": 1,
             "budget_eur": 1})
        async for doc in cur:
            opps[str(doc.get("source_id"))] = doc
    data = build_analytics(rows, opps, days=days)
    await _track(user, "outcome_analytics", days=days)
    return data


# ─────────── Joint Project (εταιρεία × συνεργαζόμενο ίδρυμα) ───────────

@router.get("/joint/draft")
async def fundsense_joint_draft(
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Σύνθεση κοινού έργου από προφίλ εταιρείας + συνεργαζόμενο ίδρυμα."""
    from backend.core.fundsense.joint import joint_draft

    result = await joint_draft(get_db(), {
        "_id": user.id, "company_name": user.company_name,
        "vat_number": user.vat_number})
    await _track(user, "joint_draft")
    return result


@router.get("/joint/gaps")
async def fundsense_joint_gaps(
    project_id: str = Query(..., min_length=8),
    source_id: str = Query(..., min_length=2),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Κενά joint έργου για πρόσκληση + πραγματικοί προτεινόμενοι εταίροι."""
    from bson import ObjectId

    from backend.core.fundsense.joint import joint_gaps
    from backend.core.fundsense.projects import get_project

    if not ObjectId.is_valid(project_id):
        raise HTTPException(400, "invalid project id")
    db = get_db()
    project = await get_project(db, user.id, ObjectId(project_id))
    if not project:
        raise HTTPException(404, "project not found")
    opportunity = await db["fs_opportunities"].find_one(
        {"source_id": source_id})
    if not opportunity:
        raise HTTPException(404, "opportunity not found")
    result = await joint_gaps(
        db, {"_id": user.id, "company_name": user.company_name},
        project, opportunity)
    await _track(user, "joint_gaps", source_id=source_id)
    return result


# ─────────────────── Institution Twin & Πίνακας ΕΛΚΕ (F9) ───────────────────

@router.get("/institution")
async def fundsense_institution_get(
    as_user: str | None = Query(None),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    from backend.core.fundsense.institutions import get_institution

    target = await _target_user_id(user, as_user)
    doc = await get_institution(get_db(), target)
    await _track(user, "institution_get")
    if not doc:
        return {"exists": False}
    return {
        "exists": True,
        "name": doc.get("name"),
        "vat": doc.get("vat"),
        "country": doc.get("country"),
        "pic": doc.get("pic"),
        "departments": doc.get("departments") or [],
        "updated_at": doc["updated_at"].isoformat()
        if doc.get("updated_at") else None,
    }


@router.put("/institution")
async def fundsense_institution_put(
    payload: InstitutionUpsert,
    as_user: str | None = Query(None),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    from backend.core.fundsense.institutions import upsert_institution

    target = await _target_user_id(user, as_user)
    doc = await upsert_institution(get_db(), target, payload)
    await _track(user, "institution_put")
    return {
        "exists": True,
        "name": doc.get("name"),
        "vat": doc.get("vat"),
        "country": doc.get("country"),
        "pic": doc.get("pic"),
        "departments": doc.get("departments") or [],
        "updated_at": doc["updated_at"].isoformat()
        if doc.get("updated_at") else None,
    }


@router.get("/dashboard")
async def fundsense_dashboard(
    as_user: str | None = Query(None),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Πίνακας ΕΛΚΕ: σχετικές προσκλήσεις + λήγουν σύντομα + pipeline έργων."""
    from backend.core.fundsense.institutions import load_dashboard

    target = await _target_user_id(user, as_user)
    await _track(user, "dashboard")
    return await load_dashboard(get_db(), target, lang=lang)


@router.get("/alerts")
async def fundsense_institution_alerts(
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Ειδοποιήσεις institution: νέα calls / deadlines / αλλαγές (dedup)."""
    from backend.core.fundsense.institution_alerts import sync_alerts
    from backend.core.fundsense.institutions import get_institution
    from backend.core.fundsense.outcomes import states_for

    db = get_db()
    institution = await get_institution(db, user.id)
    states = await states_for(db, user.id)
    data = await sync_alerts(db, user.id, institution, states)
    await _track(user, "institution_alerts")
    return data


class AlertsSeenIn(BaseModel):
    keys: list[str] = Field(default_factory=list, max_length=500)


@router.post("/alerts/seen")
async def fundsense_alerts_seen(
    payload: AlertsSeenIn,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Σήμανση ειδοποιήσεων ως αναγνωσμένων."""
    from datetime import datetime, timezone

    db = get_db()
    if not payload.keys:
        return {"updated": 0}
    res = await db["fs_institution_alerts"].update_many(
        {"user_id": user.id, "key": {"$in": payload.keys}},
        {"$set": {"seen": True,
                  "seen_at": datetime.now(timezone.utc)}})
    return {"updated": res.modified_count}


@router.get("/sectors")
async def fundsense_sectors(
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Τομείς: ταξινόμηση προκηρύξεων από κείμενο + aggregates (honest)."""
    from backend.core.fundsense.sectors import build_sectors

    db = get_db()
    opps = await db["fs_opportunities"].find(
        {}, {"_id": 0, "source_id": 1, "title": 1, "summary": 1,
             "call_status": 1, "budget_eur": 1, "deadline": 1,
             "program": 1, "raw.topicConditions": 1,
             "raw.specificObjective": 1,
             "raw.destinationDescription": 1}).to_list(2_000)
    await _track(user, "sectors")
    return build_sectors(opps)


@router.get("/partners")
async def fundsense_partners(
    keywords: str | None = Query(None, max_length=600),
    limit: int = Query(20, ge=1, le=100),
    as_user: str | None = Query(None),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Συνεργασίες: πραγματικοί συμμετέχοντες CORDIS στα θέματα του ιδρύματος."""
    from backend.core.fundsense.institutions import _all_keywords, get_institution
    from backend.core.fundsense.partners import find_partners

    db = get_db()
    target = await _target_user_id(user, as_user)
    kws = [k.strip() for k in (keywords or "").split(",") if k.strip()]
    own_name = None
    if not kws:
        institution = await get_institution(db, target)
        if institution:
            own_name = institution.get("name")
            kws = _all_keywords(institution)
    await _track(user, "partners")
    return await find_partners(db, kws, own_name=own_name, limit=limit,
                               lang=lang)


# ───────────────────────── Project Twins (F7) ─────────────────────────

@router.get("/projects")
async def fundsense_projects_list(
    as_user: str | None = Query(None),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    from backend.core.fundsense.projects import list_projects, project_public

    target = await _target_user_id(user, as_user)
    docs = await list_projects(get_db(), target)
    await _track(user, "projects_list")
    return {"items": [project_public(d, lang=lang) for d in docs]}


@router.post("/projects", status_code=201)
async def fundsense_projects_create(
    payload: "ProjectTwinCreate",
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    from backend.core.fundsense.projects import create_project, project_public

    doc = await create_project(get_db(), user.id, payload)
    await _track(user, "projects_create")
    return project_public(doc, lang=lang)


@router.patch("/projects/{project_id}")
async def fundsense_projects_patch(
    project_id: str,
    payload: ProjectTwinPatch,
    as_user: str | None = Query(None),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Ενημέρωση έργου (status pipeline, υπεύθυνος, πεδία)."""
    from bson import ObjectId

    from backend.core.fundsense.projects import project_public, update_project

    if not ObjectId.is_valid(project_id):
        raise HTTPException(400, "invalid project id")
    target = await _target_user_id(user, as_user)
    doc = await update_project(get_db(), target, ObjectId(project_id), payload)
    if not doc:
        raise HTTPException(404, "project not found")
    await _track(user, "projects_patch")
    return project_public(doc, lang=lang)


@router.delete("/projects/{project_id}", status_code=204,
               response_class=Response)
async def fundsense_projects_delete(
    project_id: str,
    as_user: str | None = Query(None),
    user: User = Depends(require_fundsense_beta()),
) -> Response:
    from bson import ObjectId

    from backend.core.fundsense.projects import PROJECTS

    if not ObjectId.is_valid(project_id):
        raise HTTPException(400, "invalid project id")
    target = await _target_user_id(user, as_user)
    res = await get_db()[PROJECTS].delete_one(
        {"_id": ObjectId(project_id), "user_id": target})
    if not res.deleted_count:
        raise HTTPException(404, "project not found")
    await _track(user, "projects_delete")
    return Response(status_code=204)


@router.get("/projects/{project_id}/matches")
async def fundsense_project_matches(
    project_id: str,
    limit: int = Query(100, ge=1, le=500),
    as_user: str | None = Query(None),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Project Twin ↔ ανοιχτές ευκαιρίες: fit + readiness + επόμενες ενέργειες."""
    from bson import ObjectId

    from backend.core.fundsense.catalog import load_opportunities
    from backend.core.fundsense.projects import (
        evaluate_project_fit,
        get_project,
        next_actions,
        project_public,
    )

    if not ObjectId.is_valid(project_id):
        raise HTTPException(400, "invalid project id")
    db = get_db()
    target = await _target_user_id(user, as_user)
    project = await get_project(db, target, ObjectId(project_id))
    if not project:
        raise HTTPException(404, "project not found")

    opps = await load_opportunities(db, limit=500)
    rows = opps["rows"]
    fit_counts = {"match": 0, "unknown": 0, "mismatch": 0}
    for row in rows:
        fit = evaluate_project_fit(project, row)
        row["fit"] = fit
        fit_counts[fit["verdict"]] += 1
    rank = {"match": 0, "unknown": 1, "mismatch": 2}
    rows.sort(key=lambda r: (
        rank[r["fit"]["verdict"]],
        r.get("days_left") if r.get("days_left") is not None else 10**6,
    ))
    await _track(user, "projects_matches", project_id=project_id)
    return {
        "project": project_public(project, lang=lang),
        "rows": rows[:limit],
        "stats": {"total": len(rows), "fit": fit_counts},
        "next_actions": next_actions(project, rows, lang=lang),
    }


# ─────────────────────── Proposal Compiler (F5) ───────────────────────

@router.post("/projects/{project_id}/compile", status_code=201)
async def fundsense_compile_proposal(
    project_id: str,
    payload: CompileRequest,
    as_user: str | None = Query(None),
    lang: str = _LANG_Q,
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    """Σύνθεση πρόχειρου φακέλου (draft + evidence map + checks + gaps)."""
    from bson import ObjectId

    from backend.core.fundsense.catalog import FUNDED
    from backend.core.fundsense.compiler import compose_proposal, save_proposal
    from backend.core.fundsense.projects import get_project
    from backend.core.fundsense.twin import load_twin

    if not ObjectId.is_valid(project_id):
        raise HTTPException(400, "invalid project id")
    db = get_db()
    target = await _target_user_id(user, as_user)
    project = await get_project(db, target, ObjectId(project_id))
    if not project:
        raise HTTPException(404, "project not found")
    opportunity = await db["fs_opportunities"].find_one(
        {"source_id": payload.source_id})
    if not opportunity:
        raise HTTPException(404, "opportunity not found")

    twin = await load_twin(db, target)
    funded = [d async for d in db[FUNDED].find(
        {}, {"source_id": 1, "title": 1, "acronym": 1, "keywords": 1,
             "ec_contribution_eur": 1, "start_date": 1, "end_date": 1,
             "source_url": 1}).limit(2000)]
    package = compose_proposal(project, opportunity, twin, funded, lang=lang)
    if payload.ai:
        from backend.core.fundsense.compiler import ai_enhance

        try:
            package = await ai_enhance(package, lang=lang)
        except Exception as exc:  # noqa: BLE001 — fallback στο deterministic v1
            logger.warning("compile: ai enhance failed: {}", exc)
            package["ai"] = {"draft": False, "error": str(exc)}
    proposal_id = await save_proposal(
        db, target, project["_id"], payload.source_id, package)
    await _track(user, "compile", source_id=payload.source_id, ai=payload.ai)
    return {"proposal_id": proposal_id, "package": package}


@router.get("/proposals")
async def fundsense_proposals_list(
    as_user: str | None = Query(None),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    from backend.core.fundsense.compiler import list_proposals

    target = await _target_user_id(user, as_user)
    return {"items": await list_proposals(get_db(), target)}


@router.get("/proposals/{proposal_id}")
async def fundsense_proposal_get(
    proposal_id: str,
    as_user: str | None = Query(None),
    user: User = Depends(require_fundsense_beta()),
) -> dict[str, Any]:
    from bson import ObjectId

    from backend.core.fundsense.compiler import get_proposal

    if not ObjectId.is_valid(proposal_id):
        raise HTTPException(400, "invalid proposal id")
    target = await _target_user_id(user, as_user)
    doc = await get_proposal(get_db(), target, ObjectId(proposal_id))
    if not doc:
        raise HTTPException(404, "proposal not found")
    return doc
