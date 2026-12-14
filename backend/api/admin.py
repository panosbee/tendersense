"""Admin API — user management, license keys, manual activation.

Όλα τα routes εδώ απαιτούν `is_admin=True`. Bootstrap admin γίνεται μέσω
του env var `ADMIN_EMAILS=...` (βλ. backend/config.py).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pymongo.errors import DuplicateKeyError

from backend.config import get_settings
from backend.core.crawler.dedup import (
    backfill_dedup_keys,
    find_and_merge_duplicates,
    run_dedup_sweep,
)
from backend.core.crawler.isupplies_discovery import (
    DEFAULT_SEED_SUBDOMAINS,
    discover_isupplies,
)
from backend.core.crawler.scheduler import get_scheduler
from backend.core.notifications.priority import sweep_priority_alerts
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.db.repositories import crawler_run_repo, license_repo, password_reset_repo, purchase_repo
from backend.deps import require_admin
from backend.models.base import utcnow
from backend.models.license import AdminUserUpdate, IssueKeyRequest
from backend.models.packages import get_package
from backend.models.purchase import FulfillPurchaseRequest
from backend.models.user import User

router = APIRouter(prefix="/api/admin", tags=["admin"])

# ── On-prem licensing & heartbeat (2kEUR+++ tier — «umbilical») ─────────────

_licensing_router = APIRouter(prefix="/api/onprem", tags=["onprem"])


class LicenseIssueRequest(BaseModel):
    org: str = Field(min_length=1, max_length=120)
    edition: str = Field(default="tender", max_length=30)
    features: list[str] = Field(default_factory=list)
    days: int = Field(default=365, ge=1, le=3650)
    grace_days: int = Field(default=30, ge=0, le=180)
    seats: int = Field(default=10, ge=1, le=10000)


@router.post("/license/issue")
async def license_issue(payload: LicenseIssueRequest,
                        _: User = Depends(require_admin)) -> dict[str, Any]:
    """Έκδοση υπογεγραμμένου license για on-prem εγκατάσταση."""
    from backend.config import get_settings
    from backend.core.investsense.licensing import issue_license

    token = issue_license(org=payload.org, edition=payload.edition,
                          features=payload.features, days=payload.days,
                          grace_days=payload.grace_days, seats=payload.seats,
                          secret=get_settings().onprem_license_secret)
    return {"license_token": token}


@router.get("/installs")
async def installs_list(_: User = Depends(require_admin)) -> dict[str, Any]:
    """On-prem εγκαταστάσεις + τελευταία heartbeats (counters only)."""
    from backend.core.investsense.licensing import list_installs
    from backend.db.mongo import get_db

    return {"installs": await list_installs(get_db())}


@_licensing_router.post("/heartbeat")
async def onprem_heartbeat(payload: dict[str, Any]) -> dict[str, Any]:
    """PUBLIC: heartbeat από on-prem (license-signed, counters only!)."""
    from backend.config import get_settings
    from backend.core.investsense.licensing import (heartbeat_doc,
                                                    record_heartbeat,
                                                    verify_license)
    from backend.db.mongo import get_db

    lic = verify_license(str(payload.get("license_token") or ""),
                         secret=get_settings().onprem_license_secret)
    if lic is None:
        raise HTTPException(status_code=403,
                            detail="Μη έγκυρο license token.")
    doc = heartbeat_doc(lic, version=str(payload.get("version") or ""),
                        counters=payload.get("counters") or {},
                        install_id=str(payload.get("install_id") or ""))
    await record_heartbeat(get_db(), doc)
    return {"ok": True, "in_grace": doc["in_grace"],
            "org": doc.get("org")}


async def _record_admin_operation(
    source: str,
    params: dict[str, Any],
    action: Callable[[], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    run_id = await crawler_run_repo.start_run(
        source=source,
        trigger="admin",
        params=params,
    )
    try:
        stats = await action()
        await crawler_run_repo.finish_run(run_id, stats=stats)
        return stats
    except Exception as exc:
        await crawler_run_repo.finish_run(run_id, error=f"{type(exc).__name__}: {exc}")
        raise


def _serialize_user(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if isinstance(v, ObjectId):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    if "_id" in out:
        out["id"] = out.pop("_id")
    out.pop("password_hash", None)
    out.pop("notification_prefs", None)
    return out


def _serialize_key(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if isinstance(v, ObjectId):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    if "_id" in out:
        out["id"] = out.pop("_id")
    return out


# ───────────────────────── Users ─────────────────────────

@router.get("/costs")
async def cost_dashboard(_: User = Depends(require_admin)) -> dict[str, Any]:
    """Κόστος LLM ανά χρήστη — agent_reports + ingestion + chat.

    Τίμια μέτρηση: μόνο ό,τι έχει πραγματικά cost_eur. €/χρήστη/ημέρα
    υπολογίζεται στα τελευταία 7 ημέρες (καλύτερη πρόβλεψη τρέχουσας ροής).
    """
    db = get_db()
    now = utcnow()
    d7 = now - timedelta(days=7)
    d30 = now - timedelta(days=30)

    def _buckets(total: float) -> dict[str, float]:
        return {"total": total, "last_7d": 0.0, "last_30d": 0.0}

    costs: dict[str, dict[str, Any]] = {}

    def _add(uid: ObjectId, name: str, cost: float, at: datetime | None) -> None:
        if not isinstance(uid, ObjectId) or not cost:
            return
        k = str(uid)
        c = costs.setdefault(k, {"user_id": k, "name": name, **_buckets(cost)})
        c["total"] += cost
        if at and at >= d7:
            c["last_7d"] += cost
        if at and at >= d30:
            c["last_30d"] += cost

    users = {str(u["_id"]): u.get("company_name") or u.get("email")
             for u in await db["users"].find({}, {"company_name": 1, "email": 1}).to_list(1000)}

    async for doc in db["agent_reports"].find(
        {"usage.cost_eur": {"$gt": 0}}, {"user_id": 1, "usage.cost_eur": 1, "created_at": 1}
    ):
        u = doc.get("usage") or {}
        _add(doc.get("user_id"), users.get(str(doc.get("user_id")), "?"),
             float(u.get("cost_eur") or 0), doc.get("created_at"))

    async for doc in db["ingestion_sessions"].find(
        {"total_cost_eur": {"$gt": 0}}, {"user_id": 1, "total_cost_eur": 1, "created_at": 1}
    ):
        _add(doc.get("user_id"), users.get(str(doc.get("user_id")), "?"),
             float(doc.get("total_cost_eur") or 0), doc.get("created_at"))

    async for doc in db["chat_sessions"].find(
        {"total_cost_eur": {"$gt": 0}}, {"user_id": 1, "total_cost_eur": 1, "created_at": 1}
    ):
        _add(doc.get("user_id"), users.get(str(doc.get("user_id")), "?"),
             float(doc.get("total_cost_eur") or 0), doc.get("created_at"))

    rows = []
    for c in costs.values():
        c["per_day_7d"] = round(c["last_7d"] / 7, 4)
        c["per_day_30d"] = round(c["last_30d"] / 30, 4)
        c["total"] = round(c["total"], 4)
        c["last_7d"] = round(c["last_7d"], 4)
        c["last_30d"] = round(c["last_30d"], 4)
        rows.append(c)
    rows.sort(key=lambda r: -r["last_7d"])
    return {
        "rows": rows,
        "totals": {
            "total_eur": round(sum(r["total"] for r in rows), 4),
            "last_7d_eur": round(sum(r["last_7d"] for r in rows), 4),
            "last_30d_eur": round(sum(r["last_30d"] for r in rows), 4),
            "per_day_eur": round(sum(r["last_7d"] for r in rows) / 7, 4),
        },
    }


@router.get("/users")
async def list_users(
    status_filter: str | None = Query(None, alias="status"),
    q: str | None = Query(None, description="Search by email/company"),
    limit: int = Query(200, ge=1, le=1000),
    skip: int = Query(0, ge=0),
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db()
    query: dict[str, Any] = {}
    if status_filter:
        query["license_status"] = status_filter
    if q:
        rx = {"$regex": q, "$options": "i"}
        query["$or"] = [{"email": rx}, {"company_name": rx}, {"vat_number": rx}]
    total = await db.users.count_documents(query)
    cursor = db.users.find(query).sort("created_at", -1).skip(skip).limit(limit)
    items = [_serialize_user(d) async for d in cursor]
    return {"total": total, "limit": limit, "skip": skip, "items": items}


@router.get("/users/{user_id}")
async def get_user(user_id: str, _admin: User = Depends(require_admin)) -> dict[str, Any]:
    if not ObjectId.is_valid(user_id):
        raise HTTPException(400, "invalid user_id")
    doc = await get_db().users.find_one({"_id": ObjectId(user_id)})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return _serialize_user(doc)


@router.patch("/users/{user_id}")
async def update_user(
    user_id: str,
    payload: AdminUserUpdate,
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Manual override: extend, set status, promote/demote admin, add notes."""
    if not ObjectId.is_valid(user_id):
        raise HTTPException(400, "invalid user_id")
    db = get_db()
    doc = await db.users.find_one({"_id": ObjectId(user_id)})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

    update: dict[str, Any] = {"updated_at": utcnow()}

    if payload.set_status is not None:
        update["license_status"] = payload.set_status
        if payload.set_status == "active" and not doc.get("license_activated_at"):
            update["license_activated_at"] = utcnow()

    if payload.extend_days:
        now = datetime.now(UTC)
        current = doc.get("license_expires_at")
        if current and current.tzinfo is None:
            current = current.replace(tzinfo=UTC)
        base = current if (current and current > now) else now
        update["license_expires_at"] = base + timedelta(days=payload.extend_days)
        update["license_status"] = "active"
        if not doc.get("license_activated_at"):
            update["license_activated_at"] = now

    if payload.is_admin is not None:
        update["is_admin"] = payload.is_admin
        # Admins χρειάζονται active license για να μην χτυπάει το gate
        if payload.is_admin and doc.get("license_status") != "active":
            update["license_status"] = "active"
            if not doc.get("license_activated_at"):
                update["license_activated_at"] = utcnow()

    if payload.set_plan is not None:
        update["plan"] = payload.set_plan
        if payload.set_plan == "enterprise" and doc.get("trial_requested") and not doc.get("trial_started_at"):
            update["trial_started_at"] = utcnow()
            update["trial_plan"] = "enterprise"

    if payload.fundsense_beta is not None:
        update["fundsense_beta"] = payload.fundsense_beta

    if payload.segment is not None:
        update["segment"] = payload.segment

    if payload.license_admin_notes is not None:
        update["license_admin_notes"] = payload.license_admin_notes

    await db.users.update_one({"_id": ObjectId(user_id)}, {"$set": update})
    fresh = await db.users.find_one({"_id": ObjectId(user_id)})
    if fresh and fresh.get("license_status") == "active" and doc.get("license_status") != "active":
        try:
            reset = await password_reset_repo.create_for_user(
                user_id=fresh["_id"],
                user_email=fresh.get("email") or "",
                user_company=fresh.get("company_name"),
                ip_address=None,
            )
            base = get_settings().public_base_url.rstrip("/")
            from backend.core.notifications.templates import send_trial_activation_email

            await send_trial_activation_email(
                fresh, reset_link=f"{base}/reset-password?token={reset.token}")
        except Exception as exc:  # noqa: BLE001
            from loguru import logger

            logger.warning("activation email failed for {}: {}", fresh.get("email"), exc)
    return _serialize_user(fresh)


class ImpersonatePayload(BaseModel):
    reason: str = Field(min_length=10, max_length=500)


def _impersonation_ip(request: Request) -> str | None:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip() or None
    return request.client.host if request.client else None


@router.post("/impersonate/{user_id}")
async def impersonate_user(
    user_id: str,
    payload: ImpersonatePayload,
    request: Request,
    admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Audited, short-lived impersonation token (15'). Admin-only.

    Δεν επιτρέπεται impersonation άλλου admin. Το token ΔΕΝ αποθηκεύεται·
    αποθηκεύεται μόνο το audit record (imp_id/reason/admin/target/IP/UA).
    """
    if not ObjectId.is_valid(user_id):
        raise HTTPException(400, "invalid user_id")
    db = get_db()
    target = await db.users.find_one({"_id": ObjectId(user_id)})
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if target.get("is_admin"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Δεν επιτρέπεται impersonation άλλου admin.")
    from backend.core.admin_impersonation import create

    return await create(
        db,
        admin_id=admin.id,
        target=target,
        reason=payload.reason,
        ip=_impersonation_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.get("/impersonations")
async def list_impersonations(
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    from backend.core.admin_impersonation import ensure_indexes, list_recent

    db = get_db()
    await ensure_indexes(db)
    return {"items": await list_recent(db, limit=limit)}


@router.post("/impersonations/{imp_id}/revoke")
async def revoke_impersonation(
    imp_id: str,
    admin: User = Depends(require_admin),
) -> dict[str, bool]:
    from backend.core.admin_impersonation import revoke

    ok = await revoke(get_db(), imp_id, admin.id)
    if not ok:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Impersonation not found")
    return {"ok": True}


@router.post("/users/{user_id}/verify-authority")
async def verify_authority(
    user_id: str,
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Εγκρίνει τον φορέα ενός public_authority χρήστη (Authority Profile).

    Μετά την έγκριση η επωνυμία/ΑΦΜ ΚΛΕΙΔΩΝΟΥΝ — αλλαγή μόνο από admin.
    """
    if not ObjectId.is_valid(user_id):
        raise HTTPException(400, "invalid user_id")
    db = get_db()
    doc = await db.users.find_one({"_id": ObjectId(user_id)})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if doc.get("role") != "public_authority":
        raise HTTPException(400, "Ο χρήστης δεν είναι λογαριασμός φορέα")
    await db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {
            "authority_verified": True,
            "authority_verified_by": str(_admin.id),
            "authority_verified_at": utcnow(),
            "updated_at": utcnow(),
        }})
    await db["authority_profiles"].update_one(
        {"user_id": ObjectId(user_id)},
        {"$set": {"verified": True, "updated_at": utcnow()}})
    fresh = await db.users.find_one({"_id": ObjectId(user_id)})
    return _serialize_user(fresh)


# ───────────────────────── License keys ─────────────────────────

@router.post("/keys", status_code=status.HTTP_201_CREATED)
async def issue_key(
    payload: IssueKeyRequest,
    admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Δημιουργεί ένα νέο κλειδί — το αντιγράφεις και το στέλνεις στον πελάτη
    αφού πληρώσει το τιμολόγιο που εξέδωσες."""
    key = await license_repo.create_key(
        duration_days=payload.duration_days,
        plan=payload.plan,
        created_by=admin.id,
        created_for_email=payload.created_for_email,
        invoice_number=payload.invoice_number,
        amount_eur=payload.amount_eur,
        notes=payload.notes,
    )
    return _serialize_key(key.to_mongo() | {"_id": key.id})


@router.get("/keys")
async def list_keys(
    limit: int = Query(200, ge=1, le=1000),
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    docs = await license_repo.list_keys(limit=limit)
    return {"total": len(docs), "items": [_serialize_key(d) for d in docs]}


@router.delete("/keys/{key_id}")
async def revoke_key(
    key_id: str,
    _admin: User = Depends(require_admin),
) -> dict[str, str]:
    if not ObjectId.is_valid(key_id):
        raise HTTPException(400, "invalid key_id")
    ok = await license_repo.revoke_key(ObjectId(key_id))
    if not ok:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Δεν μπορεί να ανακληθεί (ίσως έχει ήδη εξαργυρωθεί ή ανακληθεί)",
        )
    return {"status": "revoked"}


# ───────────────────────── Stats ─────────────────────────

@router.get("/stats")
async def admin_stats(_admin: User = Depends(require_admin)) -> dict[str, Any]:
    db = get_db()
    pipeline = [{"$group": {"_id": "$license_status", "count": {"$sum": 1}}}]
    by_status: dict[str, int] = {}
    async for d in db.users.aggregate(pipeline):
        by_status[d["_id"] or "unknown"] = d["count"]
    total_users = sum(by_status.values())
    keys_total = await db.license_keys.count_documents({})
    keys_unused = await db.license_keys.count_documents({"status": "unused"})
    keys_redeemed = await db.license_keys.count_documents({"status": "redeemed"})
    revenue = 0.0
    async for d in db.license_keys.aggregate([
        {"$match": {"status": "redeemed", "amount_eur": {"$ne": None}}},
        {"$group": {"_id": None, "sum": {"$sum": "$amount_eur"}}},
    ]):
        revenue = float(d.get("sum") or 0.0)
    return {
        "users_total": total_users,
        "users_by_status": by_status,
        "keys_total": keys_total,
        "keys_unused": keys_unused,
        "keys_redeemed": keys_redeemed,
        "revenue_eur": revenue,
        "purchases_pending": await purchase_repo.count_pending(),
        "resets_pending": await password_reset_repo.count_pending(),
    }


# ───────────────────────── Purchase requests ─────────────────────────

def _serialize_purchase(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if isinstance(v, ObjectId):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    if "_id" in out:
        out["id"] = out.pop("_id")
    return out


@router.get("/llm-usage")
async def llm_usage(
    days: int = Query(14, ge=1, le=90),
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Κόστος/χρήση LLM ανά ημέρα + status του ημερήσιου kill switch."""
    from datetime import date, timedelta

    from backend.config import get_settings
    from backend.core.ai.llm_client import budget_blocked

    db = get_db()
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    rows = [r async for r in db["llm_usage"].aggregate([
        {"$match": {"day": {"$gte": since}}},
        {"$group": {"_id": "$day", "calls": {"$sum": "$calls"},
                    "input_tokens": {"$sum": "$input_tokens"},
                    "output_tokens": {"$sum": "$output_tokens"},
                    "cost_eur": {"$sum": "$cost_eur"}}},
        {"$sort": {"_id": -1}}])]
    daily = [{
        "day": r["_id"], "calls": int(r["calls"] or 0),
        "input_tokens": int(r["input_tokens"] or 0),
        "output_tokens": int(r["output_tokens"] or 0),
        "cost_eur": round(float(r["cost_eur"] or 0), 4),
    } for r in rows]
    today = date.today().isoformat()
    today_cost = next((d["cost_eur"] for d in daily if d["day"] == today),
                      0.0)
    settings = get_settings()
    return {
        "days": days,
        "daily": daily,
        "today_cost_eur": today_cost,
        "budget_eur": settings.llm_daily_budget_eur,
        "blocked": budget_blocked(),
        "note": ("Κόστος από πραγματικά tokens κάθε κλήσης (DeepSeek pricing· "
                 "peak, συντηρητικό)."),
    }


@router.get("/fundsense-pilot")
async def fundsense_pilot(
    days: int = Query(14, ge=1, le=90),
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Μετρικά pilot FundSense: χρήση ανά org (kill criteria του blueprint)."""
    since = datetime.now(UTC) - timedelta(days=days)
    db = get_db()
    rows = [r async for r in db["engagement_events"].aggregate([
        {"$match": {"kind": {"$regex": "^fundsense_"},
                    "created_at": {"$gte": since}}},
        {"$group": {
            "_id": {"user_id": "$user_id", "kind": "$kind"},
            "n": {"$sum": 1},
            "last": {"$max": "$created_at"},
        }},
    ])]
    users: dict[str, dict[str, Any]] = {}
    for r in rows:
        uid = str(r["_id"]["user_id"])
        entry = users.setdefault(uid, {
            "user_id": uid, "total": 0, "by_kind": {}, "last_seen": None})
        entry["by_kind"][r["_id"]["kind"]] = int(r["n"])
        entry["total"] += int(r["n"])
        last = r.get("last")
        if last and (entry["last_seen"] is None or last > entry["last_seen"]):
            entry["last_seen"] = last
    for uid, entry in users.items():
        if ObjectId.is_valid(uid):
            u = await db.users.find_one(
                {"_id": ObjectId(uid)}, {"email": 1, "fundsense_beta": 1})
            entry["email"] = (u or {}).get("email")
            entry["fundsense_beta"] = bool((u or {}).get("fundsense_beta"))
        entry["last_seen"] = (
            entry["last_seen"].isoformat() if entry["last_seen"] else None)
    pilot_orgs = [{
        "email": u.get("email"), "plan": u.get("plan"),
        "license_status": u.get("license_status"),
    } async for u in db.users.find(
        {"fundsense_beta": True},
        {"email": 1, "plan": 1, "license_status": 1})]
    from backend.core.fundsense.outcomes import summary as outcomes_summary

    return {
        "since": since.isoformat(),
        "days": days,
        "active_users": sorted(users.values(), key=lambda x: -x["total"]),
        "pilot_orgs": pilot_orgs,
        "outcomes": await outcomes_summary(db, days=days),
        "totals": {
            "events": sum(e["total"] for e in users.values()),
            "active_orgs": len(users),
        },
    }


@router.get("/purchases")
async def list_purchases(
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(200, ge=1, le=1000),
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    docs = await purchase_repo.list_all(status=status_filter, limit=limit)
    return {"total": len(docs), "items": [_serialize_purchase(d) for d in docs]}


@router.post("/purchases/{req_id}/fulfill", status_code=status.HTTP_201_CREATED)
async def fulfill_purchase(
    req_id: str,
    payload: FulfillPurchaseRequest,
    admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Έκδοση κλειδιού για το purchase request με τη σωστή διάρκεια.
    Δεν ενεργοποιεί τον χρήστη — απλώς δίνει το κλειδί. Ο πελάτης πρέπει
    να το εισάγει στο /activate για να ξεκινήσει το countdown."""
    if not ObjectId.is_valid(req_id):
        raise HTTPException(400, "invalid request id")
    doc = await purchase_repo.find(ObjectId(req_id))
    if not doc:
        raise HTTPException(404, "Purchase request not found")
    if doc["status"] != "pending":
        raise HTTPException(409, f"Request status is {doc['status']}")

    pkg = get_package(doc["package_code"])
    if not pkg:
        raise HTTPException(500, f"Unknown package {doc['package_code']}")

    key = await license_repo.create_key(
        duration_days=pkg.duration_days,
        created_by=admin.id,
        plan=doc.get("plan") or "starter",
        created_for_email=doc["user_email"],
        invoice_number=payload.invoice_number,
        amount_eur=doc["package_price_eur"],
        notes=payload.admin_notes or f"Purchase {req_id} ({pkg.label})",
    )
    await purchase_repo.mark_fulfilled(
        ObjectId(req_id),
        key_id=key.id,
        key_str=key.key,
        invoice_number=payload.invoice_number,
        admin_notes=payload.admin_notes,
    )
    return _serialize_key(key.to_mongo() | {"_id": key.id})


@router.post("/purchases/{req_id}/cancel")
async def cancel_purchase(
    req_id: str,
    _admin: User = Depends(require_admin),
) -> dict[str, str]:
    if not ObjectId.is_valid(req_id):
        raise HTTPException(400, "invalid request id")
    ok = await purchase_repo.cancel(ObjectId(req_id))
    if not ok:
        raise HTTPException(409, "Δεν μπορεί να ακυρωθεί (μάλλον έχει ήδη fulfilled)")
    return {"status": "cancelled"}


# ───────────────────────── Password resets ─────────────────────────

@router.get("/password-resets")
async def list_resets(_admin: User = Depends(require_admin)) -> dict[str, Any]:
    """Επιστρέφει pending reset tokens μαζί με ready-made link για copy/paste."""
    docs = await password_reset_repo.list_pending(limit=100)
    base = get_settings().public_base_url.rstrip("/")
    out = []
    for d in docs:
        item = _serialize_purchase(d)
        item["reset_link"] = f"{base}/reset-password?token={d['token']}"
        out.append(item)
    return {"total": len(out), "items": out}


# ───────────────────── iSupplies auto-discovery ─────────────────────

@router.post("/discovery/isupplies")
async def run_isupplies_discovery(
    candidates: list[str] | None = None,
    use_seed: bool = True,
    persist: bool = True,
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Probe candidate iSupplies subdomains και upsert όσα είναι ζωντανά.

    Body (optional): JSON list[str] με extra subdomains (πχ ["foo","bar"]).
    Query params:
        - use_seed=true: συμπεριλαμβάνει τα DEFAULT_SEED_SUBDOMAINS
        - persist=false: dry-run (μόνο probe, χωρίς upsert)
    """
    cand_set: set[str] = set()
    if use_seed:
        cand_set.update(DEFAULT_SEED_SUBDOMAINS)
    if candidates:
        for c in candidates:
            c = (c or "").strip().lower()
            if c and "." not in c and " " not in c:
                cand_set.add(c)
    if not cand_set:
        raise HTTPException(400, "Δώσε candidates ή use_seed=true")
    sorted_candidates = sorted(cand_set)
    return await _record_admin_operation(
        "isupplies_discovery",
        {
            "candidates": sorted_candidates,
            "use_seed": use_seed,
            "persist": persist,
        },
        lambda: discover_isupplies(candidates=sorted_candidates, persist=persist),
    )


# ───────────────────── Tender deduplication ─────────────────────

@router.post("/dedup/sweep")
async def admin_dedup_sweep(
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Πλήρες sweep: extract ΑΔΑ/ΑΔΑΜ keys + merge duplicates."""
    return await _record_admin_operation("dedup_sweep", {}, run_dedup_sweep)


@router.post("/dedup/backfill")
async def admin_dedup_backfill(
    batch_size: int = Query(2000, ge=1, le=10000),
    _admin: User = Depends(require_admin),
) -> dict[str, int]:
    """Συμπληρώνει ``dedup_keys`` σε tenders που δεν τα έχουν."""
    return await _record_admin_operation(
        "dedup_backfill",
        {"batch_size": batch_size},
        lambda: backfill_dedup_keys(batch_size=batch_size),
    )


@router.post("/dedup/merge")
async def admin_dedup_merge(
    dry_run: bool = Query(False),
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Συγχωνεύει duplicates βάσει υπαρχόντων dedup_keys."""
    return await _record_admin_operation(
        "dedup_merge",
        {"dry_run": dry_run},
        lambda: find_and_merge_duplicates(dry_run=dry_run),
    )


# ───────────────────── Priority alerts ─────────────────────
@router.post("/priority/sweep")
async def admin_priority_sweep(
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Άμεση εκτέλεση σάρωσης priority alerts (πέρα από τον scheduler)."""
    return await _record_admin_operation("priority_alerts", {}, sweep_priority_alerts)


# ───────────────────── Operations health ─────────────────────
_SCHEDULER_HEARTBEAT = "/var/www/tendersense/storage/tendersense_scheduler_heartbeat"


def _heartbeat_snapshot() -> dict[str, Any]:
    """Fallback liveness when the scheduler event loop is too busy for HTTP."""
    try:
        raw = Path(_SCHEDULER_HEARTBEAT).read_text(encoding="utf-8").strip()
        beat = datetime.fromisoformat(raw)
        if beat.tzinfo is None:
            beat = beat.replace(tzinfo=UTC)
        age = max(0, int((datetime.now(UTC) - beat).total_seconds()))
        if age <= 120:
            return {
                "running": True, "jobs": [], "jobs_known": False,
                "available": True, "owner": "scheduler:heartbeat",
                "heartbeat_age_sec": age, "error": None,
            }
        return {
            "running": False, "jobs": [], "jobs_known": False,
            "available": False, "owner": "scheduler:heartbeat",
            "heartbeat_age_sec": age,
            "error": f"scheduler heartbeat stale ({age}s)",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "running": False, "jobs": [], "jobs_known": False,
            "available": False, "owner": "scheduler:heartbeat",
            "heartbeat_age_sec": None,
            "error": f"heartbeat unavailable: {type(exc).__name__}",
        }


def _scheduler_payload(scheduler: Any, *, owner: str) -> dict[str, Any]:
    return {
        "running": bool(scheduler.running),
        "jobs": [
            {
                "id": job.id,
                "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
                "trigger": str(job.trigger),
            }
            for job in scheduler.get_jobs()
        ],
        "jobs_known": True,
        "available": True,
        "owner": owner,
        "heartbeat_age_sec": None,
        "error": None,
    }


async def _scheduler_snapshot(request: Request) -> dict[str, Any]:
    """Read the scheduler from its owner process (8301), not from a web worker.

    Web workers intentionally do not own APScheduler. Returning ``running:
    false`` there made the admin panel report a perfectly healthy scheduler as
    "stopped / 0 jobs". If the scheduler HTTP endpoint is slow/unreachable we
    fall back to its independent heartbeat file; ``available: false`` is used
    only when neither proves liveness.
    """
    scheduler = get_scheduler()
    if scheduler is not None:
        return _scheduler_payload(scheduler, owner="local")

    headers: dict[str, str] = {}
    authorization = request.headers.get("authorization")
    if authorization:
        headers["Authorization"] = authorization
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            response = await client.get(
                "http://127.0.0.1:8301/api/crawler/status",
                headers=headers,
            )
        if response.status_code == 200:
            data = response.json()
            return {
                "running": bool(data.get("running")),
                "jobs": data.get("jobs") or [],
                "jobs_known": True,
                "available": True,
                "owner": "scheduler:8301",
                "heartbeat_age_sec": None,
                "error": None,
            }
    except Exception:  # noqa: BLE001
        pass

    return _heartbeat_snapshot()


@router.get("/operations/health")
async def operations_health(
    request: Request,
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Operational source health for the admin dashboard."""
    return {
        "scheduler": await _scheduler_snapshot(request),
        "sources": await crawler_run_repo.source_health(),
        "background_jobs": await crawler_run_repo.background_health(),
        "recent_runs": await crawler_run_repo.list_recent(limit=20),
    }


@router.get("/operations/runs")
async def operations_runs(
    source: str | None = Query(
        None,
        pattern="^(isupplies|diavgeia|kimdis|eshdis|enrich_details|notifications_sweep|agents_auto_runner|isupplies_discovery|dedup_sweep|dedup_backfill|dedup_merge|priority_alerts)$",
    ),
    limit: int = Query(50, ge=1, le=200),
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Recent crawler run ledger entries."""
    items = await crawler_run_repo.list_recent(source=source, limit=limit)
    return {"total": len(items), "items": items}


@router.get("/coverage")
async def coverage_benchmark(_admin: User = Depends(require_admin)) -> dict[str, Any]:
    """Κάλυψη ενεργών διαγωνισμών — ο υπ' αριθμόν 1 δείκτης υγείας."""
    db = get_db()
    doc = await db.bi_coverage_benchmark.find_one({}, sort=[("built_at", -1)])
    if not doc:
        return {"error": "Δεν έχει τρέξει ακόμα benchmark κάλυψης."}
    now = datetime.now(UTC)
    q = {
        "final_submission_date": {"$gte": now},
        "cancelled": False,
        "is_amendment": False,
    }
    doc["live_active_notices"] = await db.kimdis_notices.count_documents(q)
    doc["live_esidis_notices"] = await db.kimdis_notices.count_documents({
        **q, "digital_platform.value": {"$regex": "^ΕΣΗΔΗΣ"},
    })
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in doc.items() if k != "_id"}


@router.get("/semantic-stats")
async def semantic_stats(_admin: User = Depends(require_admin)) -> dict[str, Any]:
    """Semantic layer: πρόοδος NER/relations + entity/edge counts ανά τύπο."""
    db = get_db()
    corpora: dict[str, Any] = {}
    for name in ("tenders", "deliberations", "pre_tender_signals",
                 "funding_calls", "ted_notices"):
        coll = db[name]
        total = await coll.count_documents({})
        ner_done = await coll.count_documents({"ner_extracted_at": {"$exists": True, "$ne": None}})
        rel_done = await coll.count_documents(
            {"relations_extracted_at": {"$exists": True, "$ne": None}})
        corpora[name] = {"total": total, "ner_done": ner_done, "relations_done": rel_done}

    entity_rows = await db.market_entities.aggregate([
        {"$group": {"_id": "$entity_type", "n": {"$sum": 1}}},
        {"$sort": {"n": -1}},
    ]).to_list(30)
    edge_rows = await db.market_edges.aggregate([
        {"$group": {"_id": "$relation", "n": {"$sum": 1}}},
        {"$sort": {"n": -1}},
    ]).to_list(30)
    return {
        "corpora": corpora,
        "entities_total": await db.market_entities.count_documents({}),
        "edges_total": await db.market_edges.count_documents({}),
        "entities_by_type": {r["_id"]: r["n"] for r in entity_rows},
        "edges_by_relation": {r["_id"]: r["n"] for r in edge_rows},
    }


class ParticipationTextIn(BaseModel):
    tender_source: str = Field(min_length=2, max_length=40)
    source_id: str = Field(min_length=2, max_length=60)
    text: str = Field(min_length=80, max_length=60000)
    tender_title: str | None = Field(default=None, max_length=300)
    ada: str | None = Field(default=None, max_length=40)


@router.post("/participation/extract")
async def participation_extract(
    payload: ParticipationTextIn,
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Evidence-locked εξαγωγή συμμετεχόντων από πρακτικό/απόφαση.

    Χρήση: paste κειμένου πρακτικού → `tender_participants` (quote-verified).
    Η αυτόματη άντληση εγγράφων (Διαύγεια/ΕΣΗΔΗΣ) είναι το επόμενο βήμα."""
    from backend.core.company_bi.participation import (
        extract_participants,
        save_participants,
    )

    try:
        result = await extract_participants(payload.text, payload.tender_title)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    saved = await save_participants(
        get_db(), payload.tender_source, payload.source_id,
        result["participants"], source_note=result.get("note"), ada=payload.ada,
    )
    return {
        "participants": result["participants"],
        "saved_new": saved,
        "note": result.get("note"),
    }


@router.get("/plans")
async def admin_plans(_admin: User = Depends(require_admin)) -> dict[str, Any]:
    """Ο κατάλογος πλάνων (single source of truth) — για το admin UI."""
    from backend.core.billing.plans import BI_REPORTS, public_catalog

    return {
        "plans": public_catalog(),
        "bi_reports": [
            {"key": k, "label": v["label"], "min_plan": v["min_plan"]}
            for k, v in BI_REPORTS.items()
        ],
    }


@router.get("/matcher-quality")
async def matcher_quality(
    days: int = Query(90, ge=7, le=730),
    _admin: User = Depends(require_admin),
) -> dict[str, Any]:
    """Matcher quality metrics from user feedback (the ground truth).

    Precision = θετικές αποφάσεις / όλες οι αποφάσεις. Θετικές: ενδιαφέρον,
    draft, υποβολή, νίκη — όποιος έφτασε ως εκεί, το match τού άξιζε.
    Gate agreement = how often the AI gate's verdict matched the user's
    final call on the same match. Monthly breakdown included for trend.
    """
    db = get_db()
    since = datetime.now(UTC) - timedelta(days=days)

    positive = {"interested", "drafted", "submitted", "won"}
    negative = {"dismissed", "lost"}

    feedback_docs = await db.matches.find(
        {
            "product_deleted_at": None,
            "user_feedback_at": {"$gte": since},
            "user_status": {"$in": list(positive | negative)},
        },
        {
            "user_status": 1,
            "ai_gate_decision": 1,
            "user_feedback_at": 1,
            "score": 1,
        },
    ).to_list(50000)

    total = len(feedback_docs)
    user_positive = sum(1 for d in feedback_docs if d.get("user_status") in positive)
    precision = round(user_positive / total * 100, 1) if total else None

    agree = 0
    disagree = 0
    no_gate = 0
    for d in feedback_docs:
        decision = d.get("ai_gate_decision")
        if decision not in ("compatible", "possible_equivalent", "incompatible"):
            no_gate += 1
            continue
        ai_positive = decision in ("compatible", "possible_equivalent")
        user_pos = d.get("user_status") in positive
        if ai_positive == user_pos:
            agree += 1
        else:
            disagree += 1
    gate_total = agree + disagree
    agreement = round(agree / gate_total * 100, 1) if gate_total else None

    monthly: dict[str, dict[str, int]] = {}
    for d in feedback_docs:
        fb = d.get("user_feedback_at")
        key = fb.strftime("%Y-%m") if fb else "unknown"
        slot = monthly.setdefault(key, {"total": 0, "positive": 0})
        slot["total"] += 1
        if d.get("user_status") in positive:
            slot["positive"] += 1

    return {
        "window_days": days,
        "feedback_total": total,
        "precision_pct": precision,
        "gate_agreement_pct": agreement,
        "gate_decisions": gate_total,
        "gate_missing": no_gate,
        "monthly": [
            {
                "month": k,
                "total": v["total"],
                "positive": v["positive"],
                "precision_pct": round(v["positive"] / v["total"] * 100, 1) if v["total"] else None,
            }
            for k, v in sorted(monthly.items())
        ],
    }




@router.get("/queue-quarantine")
async def queue_quarantine(
    limit: int = Query(default=100, ge=1, le=200),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    """Operator view of exhausted queue claims; payloads are preserved."""
    from collections import Counter

    db = get_db()
    coll = db["queue_quarantine"]
    total = await coll.count_documents({})
    rows = await coll.find({}).sort("created_at", -1).limit(limit).to_list(limit)
    by_queue: Counter[str] = Counter()
    by_reason: Counter[str] = Counter()
    oldest = None
    last24 = 0
    now = datetime.now(UTC)
    items: list[dict[str, Any]] = []
    for r in rows:
        by_queue[str(r.get("queue") or "unknown")] += 1
        by_reason[str(r.get("reason") or "unknown")[:120]] += 1
        created = r.get("created_at")
        if isinstance(created, datetime):
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            oldest = created if oldest is None or created < oldest else oldest
            if (now - created).total_seconds() <= 86400:
                last24 += 1
        items.append({
            "id": str(r.get("_id")),
            "queue": r.get("queue"),
            "attempts": r.get("attempts"),
            "reason": r.get("reason"),
            "created_at": created.isoformat() if isinstance(created, datetime) else created,
            "source_id": str(r.get("source_id") or ""),
            "payload": (r.get("doc") or {}),
        })
    return {
        "total": total,
        "last_24h": last24,
        "by_queue": dict(by_queue),
        "by_reason": dict(by_reason),
        "oldest_at": oldest.isoformat() if isinstance(oldest, datetime) else None,
        "items": items,
        "note": "Quarantine holds exhausted claims; no source rows were deleted.",
    }


@router.post("/queue-quarantine/{qid}/requeue")
async def queue_quarantine_requeue(
    qid: str,
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    """Requeue one quarantined item with a fresh claim counter."""
    allowed = {"crawler_pending_tenders", "pending_match_tenders"}
    db = get_db()
    q = await db["queue_quarantine"].find_one({"_id": qid})
    if not q:
        raise HTTPException(404, "quarantine item not found")
    queue = str(q.get("queue") or "")
    if queue not in allowed:
        raise HTTPException(400, "unsupported queue")
    payload = dict(q.get("doc") or {})
    if not payload.get("_id"):
        raise HTTPException(400, "quarantine payload has no source id")
    for k in ("claim_owner", "claim_until", "claimed_at", "claim_attempts"):
        payload.pop(k, None)
    try:
        key = {"source": payload.get("source"),
               "source_id": payload.get("source_id")}
        existing = await db[queue].find_one(key, {"_id": 1})
        if existing is None:
            await db[queue].insert_one(payload)
        await db["queue_quarantine"].delete_one({"_id": qid})
    except DuplicateKeyError:
        await db["queue_quarantine"].delete_one({"_id": qid})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"requeue failed: {exc}")
    return {"ok": True, "queue": queue,
            "source_id": str(payload.get("_id"))}


@router.get("/job-runs")
async def job_runs_list(
    limit: int = Query(default=100, ge=1, le=500),
    status: str | None = Query(default=None, max_length=30),
    job_id: str | None = Query(default=None, max_length=80),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    from backend.core.jobs.runs import list_runs

    db = get_db()
    items = await list_runs(limit=limit, status=status, job_id=job_id)
    return {
        "items": items,
        "running": await db["job_runs"].count_documents({"status": "running"}),
        "failed_24h": await db["job_runs"].count_documents({
            "status": "failed",
            "started_at": {"$gte": datetime.now(UTC) - timedelta(hours=24)},
        }),
        "total": await db["job_runs"].count_documents({}),
    }
