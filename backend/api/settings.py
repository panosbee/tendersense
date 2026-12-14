"""Settings API — user notification preferences + delivery tests."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field

from backend.config import get_settings
from backend.core.notifications.service import (
    notify_user,
    send_test_email,
    send_test_telegram,
)
from backend.db.mongo import get_db
from backend.deps import get_current_user
from backend.models.base import utcnow
from backend.models.user import NotificationPrefs, User, MatchSettings


router = APIRouter(prefix="/api/settings", tags=["settings"])


class NotificationPrefsUpdate(BaseModel):
    enabled: bool | None = None
    min_score: float | None = Field(default=None, ge=0.0, le=1.0)
    max_per_run: int | None = Field(default=None, ge=1, le=50)
    telegram_enabled: bool | None = None
    telegram_chat_id: str | None = None
    teams_enabled: bool | None = None
    email_enabled: bool | None = None
    email_address: EmailStr | None = None
    quiet_hours_start: int | None = Field(default=None, ge=0, le=23)
    quiet_hours_end: int | None = Field(default=None, ge=0, le=23)


@router.get("/notifications")
async def get_notification_prefs(user: User = Depends(get_current_user)) -> dict[str, Any]:
    s = get_settings()
    return {
        "prefs": user.notification_prefs.model_dump(),
        "platform": {
            "telegram_bot_configured": bool(s.telegram_bot_token),
            "teams_webhook_configured": bool(s.teams_webhook_url),
            "smtp_configured": bool(s.smtp_host and s.smtp_from_email),
            "interval_min": s.notifications_interval_min,
            "app_base_url": s.notifications_app_base_url,
        },
    }


@router.patch("/notifications")
async def update_notification_prefs(
    payload: NotificationPrefsUpdate,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    incoming = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    if not incoming:
        return {"prefs": user.notification_prefs.model_dump()}

    # Merge over existing then validate (catches bad combos)
    merged = {**user.notification_prefs.model_dump(), **incoming}
    try:
        new_prefs = NotificationPrefs.model_validate(merged)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid prefs: {e}")

    set_doc: dict[str, Any] = {"notification_prefs": new_prefs.model_dump(), "updated_at": utcnow()}
    await get_db().users.update_one({"_id": user.id}, {"$set": set_doc})
    return {"prefs": new_prefs.model_dump()}


class BidFloorPayload(BaseModel):
    # None = καθαρισμός (χωρίς φίλτρο). 0 = ρητά «όλα» (ίδιο με καθαρισμό).
    min_contract_value_eur: float | None = Field(default=None, ge=0)


@router.get("/bid-floor")
async def get_bid_floor(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Enterprise floor προφίλ — κατώτατη αξία έργου."""
    return {"min_contract_value_eur": getattr(user, "min_contract_value_eur", None)}


@router.patch("/bid-floor")
async def update_bid_floor(
    payload: BidFloorPayload,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    value = payload.min_contract_value_eur
    if value is not None and value <= 0:
        value = None
    await get_db().users.update_one(
        {"_id": user.id},
        {"$set": {"min_contract_value_eur": value, "updated_at": utcnow()}},
    )
    return {"min_contract_value_eur": value}


class TestPayload(BaseModel):
    channel: str = Field(pattern="^(telegram|email)$")


class EconomicsPayload(BaseModel):
    default_margin_pct: float | None = Field(default=None, ge=0, le=60)
    bid_cost_pct_of_value: float | None = Field(default=None, ge=0, le=10)
    team: dict[str, int] | None = None
    annual_bid_budget_eur: int | None = Field(default=None, ge=0)
    priority_sectors: list[str] | None = None
    risk_appetite: str | None = Field(default=None, pattern="^(low|medium|high)$")


@router.get("/economics")
async def get_economics(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Company economics: margins/bid cost/capacity — inputs για EV & optimizer."""
    from backend.core.company_bi.economics import defaults_for, validate_economics

    current = getattr(user, "economics", None)
    if current:
        cleaned = validate_economics(current)
        return {"economics": cleaned, "source": "user"}
    return {"economics": defaults_for(None), "source": "sector_defaults"}


@router.patch("/economics")
async def update_economics(
    payload: EconomicsPayload,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.core.company_bi.economics import validate_economics

    base = dict(getattr(user, "economics", None) or {})
    incoming = payload.model_dump(exclude_none=True)
    base.update(incoming)
    cleaned = validate_economics(base)
    await get_db().users.update_one(
        {"_id": user.id},
        {"$set": {"economics": cleaned, "updated_at": utcnow()}},
    )
    return {"economics": cleaned, "source": "user"}


@router.post("/notifications/test")
async def test_channel(
    payload: TestPayload, user: User = Depends(get_current_user)
) -> dict[str, Any]:
    user_doc = await get_db().users.find_one({"_id": user.id})
    if not user_doc:
        raise HTTPException(status_code=404, detail="User not found")
    if payload.channel == "telegram":
        ok = await send_test_telegram(user_doc)
        if not ok:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Telegram δεν στάλθηκε. Έλεγξε ότι (1) ο bot token είναι "
                    "ρυθμισμένος server-side, (2) έχεις δώσει σωστό chat_id, "
                    "(3) έχεις στείλει /start στο bot."
                ),
            )
        return {"ok": True, "channel": "telegram"}
    else:
        ok = await send_test_email(user_doc)
        if not ok:
            raise HTTPException(
                status_code=400,
                detail="Email δεν στάλθηκε. Έλεγξε SMTP config server-side και email_address.",
            )
        return {"ok": True, "channel": "email"}


@router.post("/notifications/run-now")
async def run_now(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Trigger an immediate notification sweep for the current user."""
    user_doc = await get_db().users.find_one({"_id": user.id})
    if not user_doc:
        raise HTTPException(status_code=404, detail="User not found")
    return await notify_user(user_doc)


# ── Match settings (per-user thresholds for the matching pipeline) ──────────
class MatchSettingsUpdate(BaseModel):
    persist_threshold: float | None = Field(default=None, ge=0.45, le=1.0)
    display_threshold: float | None = Field(default=None, ge=0.0, le=1.0)


@router.get("/match")
async def get_match_settings(user: User = Depends(get_current_user)) -> dict[str, Any]:
    return {"settings": user.match_settings.model_dump()}


@router.patch("/match")
async def update_match_settings(
    payload: MatchSettingsUpdate,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    incoming = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    if not incoming:
        return {"settings": user.match_settings.model_dump()}
    merged = {**user.match_settings.model_dump(), **incoming}
    try:
        new_settings = MatchSettings.model_validate(merged)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid match settings: {e}")
    await get_db().users.update_one(
        {"_id": user.id},
        {"$set": {"match_settings": new_settings.model_dump(), "updated_at": utcnow()}},
    )
    return {"settings": new_settings.model_dump()}
