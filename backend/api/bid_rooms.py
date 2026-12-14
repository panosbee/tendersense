"""Bid Room API — Φάση Γ1. Μόνο supplier tenant (Ε5)."""
from __future__ import annotations

from datetime import datetime

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from backend.core.agent.bid_room import (
    BidRoomError,
    autofill_compliance,
    create_bid_room,
    get_bid_room,
    get_version,
    list_bid_rooms,
    list_bid_rooms_all,
    list_versions,
    set_task_done,
    set_team,
    snapshot_room,
    transition_bid_room,
)
from backend.db.mongo import get_db
from backend.deps import current_org, require_supplier
from backend.core.agent.tenants import TenantError, assert_bid_permission_for_org
from backend.models.user import User

router = APIRouter(prefix="/api/bid-rooms", tags=["bid-rooms"])


async def _require_bid(user: User, action: str, org: dict | None = None) -> None:
    try:
        await assert_bid_permission_for_org(user, org, action)
    except TenantError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


class BidRoomCreate(BaseModel):
    tender_id: str
    team: list[dict[str, str]] | None = None
    template_id: str | None = None


class TemplateSave(BaseModel):
    name: str


class VersionCreate(BaseModel):
    note: str = ""


class TeamUpdate(BaseModel):
    team: list[dict[str, str]]


class TaskUpdate(BaseModel):
    task_id: str
    done: bool


class TransitionRequest(BaseModel):
    to_stage: str


@router.post("", status_code=201)
async def bid_rooms_create(
    payload: BidRoomCreate,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
):
    """«Convert Opportunity → Bid Room» — δημιουργία από διαγωνισμό."""
    from bson import ObjectId

    db = get_db()
    if not ObjectId.is_valid(payload.tender_id):
        raise HTTPException(status_code=400, detail="Άκυρο tender_id")
    tender = await db["tenders"].find_one({"_id": ObjectId(payload.tender_id)})
    if not tender:
        raise HTTPException(status_code=404, detail="Ο διαγωνισμός δεν υπάρχει")
    deadline = tender.get("deadline")
    try:
        return await create_bid_room(
            user_id=user.id,
            tender_id=payload.tender_id,
            title=tender.get("title") or "Χωρίς τίτλο",
            authority_name=tender.get("authority_name") or "—",
            deadline=deadline if isinstance(deadline, datetime) else None,
            estimated_value_eur=tender.get("estimated_value_eur"),
            team=payload.team,
            template_id=payload.template_id,
            cpv_codes=tender.get("cpv_codes"),
            tenant_id=org.get("_id") if org else user.id,
        )
    except BidRoomError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("")
async def bid_rooms_list(
    limit: int = Query(default=50, ge=1, le=100),
    user: User = Depends(require_supplier),
):
    # Isolation: ΠΑΝΤΑ μόνο τα δικά του (το admin panel δεν πρέπει να
    # βλέπει bid rooms πελατών μέσα από το supplier UI).
    return {"items": await list_bid_rooms(user.id, limit=limit)}


@router.get("/templates")
async def bid_rooms_templates(user: User = Depends(require_supplier)):
    """📋 Built-in + custom templates (sections/checklist/workback)."""
    from backend.core.agent.bid_templates import list_templates
    from backend.db.mongo import get_db

    return {"items": await list_templates(get_db(), user.id)}


@router.get("/{bid_room_id}/requirements")
async def get_bid_requirements(
    bid_room_id: str,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    from backend.core.bid_requirements.service import list_requirements

    try:
        return await list_requirements(user, bid_room_id, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{bid_room_id}/requirements/extract")
async def extract_bid_requirements(
    bid_room_id: str,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    await _require_bid(user, "edit", org)
    from backend.core.bid_requirements.service import extract_requirements

    try:
        return await extract_requirements(user, bid_room_id, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{bid_room_id}/compliance/index")
async def index_bid_compliance(
    bid_room_id: str,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    await _require_bid(user, "edit", org)
    from backend.core.bid_compliance.index import build_company_evidence_index
    from backend.core.bid_compliance.service import _room

    try:
        await _room(get_db(), user, bid_room_id)
        return await build_company_evidence_index(user, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{bid_room_id}/compliance")
async def get_bid_compliance(
    bid_room_id: str,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    from backend.core.bid_compliance.service import list_assessments

    try:
        return await list_assessments(user, bid_room_id, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{bid_room_id}/compliance/match")
async def match_bid_compliance(
    bid_room_id: str,
    semantic: bool = Query(default=False),
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    await _require_bid(user, "edit", org)
    from backend.core.bid_compliance.service import match_requirements

    try:
        return await match_requirements(user, bid_room_id, org=org, semantic=semantic)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{bid_room_id}/compliance/{assessment_id}")
async def update_bid_compliance(
    bid_room_id: str,
    assessment_id: str,
    payload: dict,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    await _require_bid(user, "review" if payload.get("status") else "edit", org)
    from backend.core.bid_compliance.service import update_assessment

    try:
        return await update_assessment(
            user, bid_room_id, assessment_id, payload, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{bid_room_id}/proposal")
async def get_bid_proposal(
    bid_room_id: str,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    from backend.core.bid_proposal.service import list_proposal

    try:
        return await list_proposal(user, bid_room_id, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{bid_room_id}/proposal/generate")
async def generate_bid_proposal(
    bid_room_id: str,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    await _require_bid(user, "edit", org)
    from backend.core.bid_proposal.service import generate_proposal

    try:
        return await generate_proposal(user, bid_room_id, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{bid_room_id}/proposal/jobs", status_code=202)
async def enqueue_bid_proposal_job(
    bid_room_id: str,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    await _require_bid(user, "edit", org)
    from backend.core.bid_proposal.jobs import enqueue

    try:
        return await enqueue(user, bid_room_id, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{bid_room_id}/proposal/jobs/{job_id}")
async def get_bid_proposal_job(
    bid_room_id: str,
    job_id: str,
    user: User = Depends(require_supplier),
) -> dict:
    from backend.core.bid_proposal.jobs import get_job

    try:
        return await get_job(user, bid_room_id, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{bid_room_id}/proposal/jobs/{job_id}/cancel")
async def cancel_bid_proposal_job(
    bid_room_id: str,
    job_id: str,
    user: User = Depends(require_supplier),
) -> dict:
    await _require_bid(user, "edit", org)
    from backend.core.bid_proposal.jobs import cancel

    try:
        return await cancel(user, bid_room_id, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{bid_room_id}/audit")
async def get_bid_audit(
    bid_room_id: str,
    limit: int = Query(default=100, ge=1, le=300),
    user: User = Depends(require_supplier),
) -> dict:
    from bson import ObjectId
    db = get_db()
    try:
        bid_oid = ObjectId(bid_room_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail="Invalid bid room") from exc
    room = await db["bid_rooms"].find_one({"_id": bid_oid, "user_id": user.id})
    if not room:
        raise HTTPException(status_code=404, detail="Bid room not found")
    rows = await db["bid_approval_events"].find(
        {"bid_id": bid_oid}).sort("at", -1).limit(limit).to_list(limit)
    return {"bid_id": str(bid_oid), "items": [{
        "id": str(row.get("_id")),
        "action": row.get("action"),
        "entity_type": row.get("entity_type"),
        "entity_id": row.get("entity_id"),
        "previous": row.get("previous"),
        "current": row.get("current"),
        "metadata": row.get("metadata") or {},
        "at": row.get("at").isoformat() if row.get("at") else None,
    } for row in rows], "total": len(rows)}


@router.get("/{bid_room_id}/proposal/packages")
async def list_bid_proposal_packages(
    bid_room_id: str,
    user: User = Depends(require_supplier),
) -> dict:
    from backend.core.bid_proposal.package import list_packages

    try:
        return await list_packages(user, bid_room_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{bid_room_id}/proposal/export")
async def export_bid_proposal(
    bid_room_id: str,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> Response:
    await _require_bid(user, "export", org)
    from backend.core.bid_compliance.gate import build_export_gate
    from backend.core.bid_proposal.export import build_bid_proposal_docx
    from backend.core.bid_proposal.package import store_package
    from backend.core.bid_proposal.service import list_proposal

    db = get_db()
    try:
        bid_oid = ObjectId(bid_room_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail="Invalid bid room") from exc
    room = await db["bid_rooms"].find_one({"_id": bid_oid, "user_id": user.id})
    if not room:
        raise HTTPException(status_code=404, detail="Bid room not found")
    gate = await build_export_gate(user, str(room.get("tender_id") or ""), org=org)
    if not gate.get("ready"):
        raise HTTPException(status_code=409, detail={"code": "export_blocked", **gate})
    proposal = await list_proposal(user, bid_room_id, org=org)
    sections = proposal.get("sections") or []
    if not sections:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "proposal_missing",
                "message": "Δεν υπάρχει proposal draft. Δημιούργησε πρώτα το LLM draft.",
            },
        )
    pending = [
        {"title": row.get("title") or row.get("section_key"), "status": row.get("status")}
        for row in sections if row.get("status") != "approved"
    ]
    if pending:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "proposal_not_approved",
                "message": f"{len(pending)} ενότητες δεν έχουν εγκριθεί.",
                "pending": pending,
            },
        )
    tender = await db["tenders"].find_one({"_id": ObjectId(str(room.get("tender_id")))}) if room.get("tender_id") else None
    content, filename = build_bid_proposal_docx(
        authority=(tender or {}).get("authority_name") or room.get("authority_name") or "",
        company=user.company_name or "",
        tender_title=(tender or {}).get("title") or room.get("title") or "",
        deadline=(tender or {}).get("deadline") or room.get("deadline"),
        sections=sections,
        compliance_summary=gate.get("message") or "",
    )
    package = await store_package(
        user=user, room=room, sections=sections, gate=gate,
        content=content, filename=filename)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-TenderSense-Package-Id": package["package_id"],
            "X-TenderSense-Package-SHA256": package["sha256"],
        },
    )


@router.patch("/{bid_room_id}/proposal/{section_id}")
async def update_bid_proposal_section(
    bid_room_id: str,
    section_id: str,
    payload: dict,
    user: User = Depends(require_supplier),
    org: dict | None = Depends(current_org),
) -> dict:
    await _require_bid(user, "approve" if payload.get("status") == "approved" else "edit", org)
    from backend.core.bid_proposal.service import update_section

    try:
        return await update_section(user, bid_room_id, section_id, payload, org=org)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{bid_room_id}/save-template", status_code=201)
async def bid_rooms_save_template(
    bid_room_id: str,
    payload: TemplateSave,
    user: User = Depends(require_supplier),
):
    """💾 Αποθήκευση του room ως reusable template."""
    from backend.core.agent.bid_room import _room_or_raise
    from backend.core.agent.bid_templates import save_template_from_room
    from backend.db.mongo import get_db

    db = get_db()
    try:
        room = await _room_or_raise(db, bid_room_id, user.id)
    except BidRoomError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return await save_template_from_room(db, user.id, room, payload.name)


@router.post("/{bid_room_id}/autofill")
async def bid_rooms_autofill(
    bid_room_id: str,
    user: User = Depends(require_supplier),
):
    """🔄 Auto-fill checklist από cached Compliance Matrix (evidence)."""
    try:
        return await autofill_compliance(bid_room_id, user.id)
    except BidRoomError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{bid_room_id}/versions", status_code=201)
async def bid_rooms_version_create(
    bid_room_id: str,
    payload: VersionCreate,
    user: User = Depends(require_supplier),
):
    """📸 Νέα έκδοση (snapshot) της προσφοράς."""
    try:
        return await snapshot_room(bid_room_id, user.id, payload.note)
    except BidRoomError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/{bid_room_id}/versions")
async def bid_rooms_versions(
    bid_room_id: str,
    user: User = Depends(require_supplier),
):
    try:
        return await list_versions(bid_room_id, user.id)
    except BidRoomError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/{bid_room_id}/versions/{version}")
async def bid_rooms_version_get(
    bid_room_id: str,
    version: int,
    user: User = Depends(require_supplier),
):
    try:
        return await get_version(bid_room_id, user.id, version)
    except BidRoomError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/{bid_room_id}")
async def bid_rooms_get(
    bid_room_id: str,
    user: User = Depends(require_supplier),
):
    try:
        return await get_bid_room(bid_room_id, user.id)
    except BidRoomError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.patch("/{bid_room_id}/team")
async def bid_rooms_team(
    bid_room_id: str,
    payload: TeamUpdate,
    user: User = Depends(require_supplier),
):
    try:
        return await set_team(bid_room_id, user.id, payload.team)
    except BidRoomError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.patch("/{bid_room_id}/tasks")
async def bid_rooms_task(
    bid_room_id: str,
    payload: TaskUpdate,
    user: User = Depends(require_supplier),
):
    try:
        return await set_task_done(bid_room_id, user.id, payload.task_id, payload.done)
    except BidRoomError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{bid_room_id}/transition")
async def bid_rooms_transition(
    bid_room_id: str,
    payload: TransitionRequest,
    user: User = Depends(require_supplier),
):
    """Μετάβαση κατάστασης — με έγκριση όπου απαιτεί η μηχανή."""
    try:
        out = await transition_bid_room(
            bid_room_id, user.id, payload.to_stage,
            approved_by=str(user.id))
        try:
            await snapshot_room(bid_room_id, user.id,
                                note=f"auto: {payload.to_stage}")
        except Exception:  # noqa: BLE001
            pass
        return out
    except BidRoomError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
