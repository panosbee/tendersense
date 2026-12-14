"""Public API v1 — η «syscall layer» του B2G OS (Φάση Β).

Versioned, read-only πάνω στον πυρήνα (ledger/replay) — αυτό που θα
δώσουμε σε ΠΑΝΟΠΤΗΣ/DMS/ERP και σε τρίτους. Auth: bearer token του
χρήστη· ό,τι επιστρέφεται είναι ΜΟΝΟ δικά του δεδομένα (tenant guard).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.deps import OrgContext, require_active_license as get_current_user
from backend.deps import current_org, require_api_key, require_feature, require_org
from backend.models.user import User

router = APIRouter(prefix="/api/v1", tags=["public-v1"])

VERSION = "1.0.0"

_require_write_actions = require_api_key("write:actions")


@router.get("/health")
async def v1_health():
    """Έκδοση του Public API — για εξωτερικά συστήματα."""
    return {"api": "tendersense-v1", "version": VERSION, "status": "ok"}


@router.get("/events")
async def v1_events(
    since_hours: int = Query(default=24, ge=1, le=720),
    event_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_feature("api_access")),
):
    """«Τι άλλαξε στον πυρήνα» — append-only events (diff σε <1s)."""
    from backend.core.agent.event_ledger import (
        events_since,
        events_since_stats,
        hours_ago,
    )

    since = hours_ago(since_hours)
    return {
        "api_version": VERSION,
        "since": since.isoformat(),
        "stats": await events_since_stats(since),
        "events": await events_since(since, event_type=event_type, limit=limit),
    }


@router.get("/projects/{project_key}")
async def v1_project_timeline(
    project_key: str,
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_feature("api_access")),
):
    """Το χρονολόγιο ΕΝΟΣ έργου από το replay (ο πυρήνας, όχι η όψη)."""
    from backend.core.agent.event_ledger import replay_timeline

    timeline = await replay_timeline(project_key)
    if not timeline:
        raise HTTPException(status_code=404, detail="Το έργο δεν υπάρχει στον πυρήνα")
    return {"api_version": VERSION, "project_key": project_key, "timeline": timeline}


async def _webhook_org(user: User, org: dict | None, *, write: bool = False):
    if org is None:
        return None
    if org.get("status") != "active":
        raise HTTPException(status_code=403, detail="Ο οργανισμός είναι ανενεργός.")
    from backend.db.repositories.organization_repo import is_member, role_for_user

    if not user.is_admin and not await is_member(org["_id"], user.id):
        raise HTTPException(status_code=403, detail="Δεν ανήκετε στον οργανισμό.")
    if write and not user.is_admin:
        role = await role_for_user(user.id, org["_id"])
        if role != "owner":
            raise HTTPException(
                status_code=403,
                detail="Μόνο owner/admin διαχειρίζεται org webhooks.")
    return org["_id"]


@router.get("/webhooks")
async def v1_webhooks_list(
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
    _plan: User = Depends(require_feature("api_access")),
):
    """Τα webhooks του τρέχοντος org (ή του χρήστη εκτός org host)."""
    from backend.core.agent.webhooks import list_registrations

    org_id = await _webhook_org(user, org, write=False)
    return {"items": await list_registrations(user.id, org_id)}


class WebhookRegister(BaseModel):
    url: str
    events: list[str]
    secret: str | None = None


class ApiKeyCreate(BaseModel):
    name: str
    scopes: list[str] = []  # legacy — το ενιαίο key έχει full data access


class ModuleManifest(BaseModel):
    slug: str
    name: str
    description: str | None = None
    author: str | None = None
    version: str | None = None
    action_protocol_version: str | None = None
    actions: list[dict]
    webhook_url: str | None = None


def _can_manage_org_keys(ctx: OrgContext) -> bool:
    return bool(ctx.user.is_admin or str(
        ctx.org.get("owner_user_id") or "") == str(ctx.user.id))


@router.post("/keys", status_code=201)
async def v1_keys_create(
    payload: ApiKeyCreate,
    ctx: OrgContext = Depends(require_org),
):
    """Δημιουργία org-scoped API key — ΕΝΑ key για όλο το Public API v1.

    Το secret εμφανίζεται ΜΙΑ φορά (hash-only). Ισχύει για REST + MCP +
    events/projects/external — header X-API-Key (X-TenderSense-Key legacy).
    """
    if not _can_manage_org_keys(ctx):
        raise HTTPException(status_code=403,
                            detail="Χρειάζεται owner ή admin για API keys.")
    from backend.core.investsense.api_keys import create_key

    out = await create_key(get_db(), ctx.org_id, name=payload.name)
    return {"id": out.get("prefix"), "name": out.get("name"),
            "secret": out.get("key"), "scopes": ["*"],
            "credits": out.get("credits")}


@router.get("/keys")
async def v1_keys_list(ctx: OrgContext = Depends(require_org)):
    from backend.core.investsense.api_keys import (
        CREDITS_COLLECTION,
        list_keys,
    )

    db = get_db()
    cr = await db[CREDITS_COLLECTION].find_one({"org_id": ctx.org_id}) or {}
    keys = await list_keys(db, ctx.org_id)
    return {"items": [{"id": k.get("prefix"), "name": k.get("name"),
                       "scopes": ["*"], "active": k.get("active"),
                       "created_at": k.get("created_at"),
                       "last_used_at": k.get("last_used_at")}
                      for k in keys],
            "credits": int(cr.get("balance") or 0)}


@router.delete("/keys/{key_id}")
async def v1_keys_revoke(key_id: str, ctx: OrgContext = Depends(require_org)):
    if not _can_manage_org_keys(ctx):
        raise HTTPException(status_code=403,
                            detail="Χρειάζεται owner ή admin για API keys.")
    from backend.core.investsense.api_keys import revoke_key

    ok = await revoke_key(get_db(), ctx.org_id, key_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Το κλειδί δεν βρέθηκε")
    return {"ok": True}


@router.get("/modules")
async def v1_modules_list():
    """Κατάλογος modules (marketplace) — ΔΗΜΟΣΙΟΣ: μόνο manifests
    (name/slug/version/description/actions), κανένα ευαίσθητο δεδομένο."""
    from backend.core.agent.modules import list_modules

    return {"items": await list_modules()}


@router.post("/modules", status_code=201)
async def v1_modules_register(
    payload: ModuleManifest,
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_feature("api_access")),
):
    """Καταχώρηση module που μιλάει το Action Protocol."""
    from backend.core.agent.modules import ModuleError, register_module

    try:
        return await register_module(user_id=user.id, manifest=payload.model_dump())
    except ModuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class ModuleActionRequest(BaseModel):
    entity: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)
    evidence: list[str] | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    context: dict | None = None


@router.post("/modules/{slug}/actions/{action}", status_code=202)
async def v1_module_action(
    slug: str,
    action: str,
    payload: ModuleActionRequest,
    key: dict = Depends(_require_write_actions),
):
    """Module action → typed action proposal (human approval required).

    Third-party modules never execute directly. The proposal is owned by
    the module owner's org and lands in the same typed-actions/audit path
    used by internal agents.
    """
    from backend.core.agent.modules import (
        ModuleError,
        ModuleForbidden,
        ModuleNotFound,
        propose_module_action,
    )

    try:
        doc = await propose_module_action(
            key=key,
            slug=slug,
            action=action,
            entity=payload.entity,
            reason=payload.reason,
            evidence=payload.evidence,
            confidence=payload.confidence,
            context=payload.context,
        )
    except ModuleNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ModuleForbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ModuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "accepted": True,
        "status": doc.get("status"),
        "action_id": doc.get("id"),
        "module": slug,
        "action": action,
        "requires_human_approval": True,
    }


@router.get("/external/events")
async def v1_external_events(
    since_hours: int = Query(default=24, ge=1, le=720),
    limit: int = Query(default=100, ge=1, le=500),
    key: dict = Depends(require_api_key("read:events")),
):
    """Δημόσιο endpoint ΜΟΝΟ με API key — η «πόρτα» για εξωτερικά συστήματα."""
    from backend.core.agent.event_ledger import (
        events_since,
        events_since_stats,
        hours_ago,
    )

    since = hours_ago(since_hours)
    return {
        "api_version": VERSION,
        "since": since.isoformat(),
        "stats": await events_since_stats(since),
        "events": await events_since(since, limit=limit),
    }


class ExternalFeedback(BaseModel):
    entity: str
    reason: str
    evidence: list[str] | None = None


@router.post("/external/feedback", status_code=202)
async def v1_external_feedback(
    payload: ExternalFeedback,
    key: dict = Depends(require_api_key("write:feedback")),
):
    """Εξωτερικό σύστημα γράφει feedback — γίνεται typed action στον ιδιοκτήτη.

    Κλείνει τον κύκλο του οικοσυστήματος: read events → act → write back —
    χωρίς ανθρώπινη μεσολάβηση, με πλήρες audit (ledger + typed_actions).
    """
    from backend.core.agent.typed_actions import ActionError, propose_action

    try:
        doc = await propose_action(
            user_id=key["user_id"],
            action="EXTERNAL_FEEDBACK",
            entity=payload.entity,
            reason=payload.reason,
            evidence=payload.evidence,
            proposed_by="external",
        )
    except ActionError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"accepted": True, "action_id": doc.get("id")}


@router.post("/webhooks", status_code=201)
async def v1_webhooks_register(
    payload: WebhookRegister,
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
    _plan: User = Depends(require_feature("api_access")),
):
    """Καταχώρηση webhook — ο πελάτης λαμβάνει συμβάντα του πυρήνα."""
    from backend.core.agent.webhooks import WebhookError, register_webhook

    org_id = await _webhook_org(user, org, write=True)
    try:
        return await register_webhook(
            user_id=user.id, url=payload.url, events=payload.events,
            secret=payload.secret, org_id=org_id)
    except WebhookError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/webhooks/{webhook_id}")
async def v1_webhooks_delete(
    webhook_id: str,
    user: User = Depends(get_current_user),
    org: dict | None = Depends(current_org),
    _plan: User = Depends(require_feature("api_access")),
):
    """Απενεργοποίηση webhook (ποτέ hard delete — audit)."""
    from backend.core.agent.webhooks import WebhookError, deactivate_webhook

    org_id = await _webhook_org(user, org, write=True)
    try:
        ok = await deactivate_webhook(webhook_id, user.id, org_id)
    except WebhookError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="Webhook δεν βρέθηκε")
    return {"ok": True}
