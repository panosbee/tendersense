"""Billing/plan endpoints — τι βλέπει ο χρήστης για τη συνδρομή του.

Η έκδοση κλειδιών παραμένει ΧΕΙΡΟΚΙΝΗΤΗ από το admin (τιμολόγιο κατόπιν
αιτήματος)· εδώ εκθέτουμε ΜΟΝΟ το τρέχον πλάνο, τα features/όρια και τον
δημόσιο κατάλογο (για τη σελίδα τιμών).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from backend.core.billing.plans import (
    BI_REPORTS,
    bi_report_allowed,
    effective_plan,
    features_for,
    get_plan,
    limits_for,
    public_catalog,
)
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/billing", tags=["billing"])


@router.get("/plan")
async def my_plan(user: User = Depends(get_current_user)) -> dict[str, Any]:
    from backend.core.usage import get_month

    plan_key = effective_plan(user)
    plan = get_plan(plan_key)
    expires = getattr(user, "license_expires_at", None)
    return {
        "plan": plan_key,
        "label": plan["label"],
        "price_eur_month": plan["price_eur_month"],
        "features": features_for(user),
        "limits": limits_for(user),
        "usage": await get_month(user.id),
        "bi_reports_allowed": [k for k in BI_REPORTS if bi_report_allowed(user, k)],
        "license_status": getattr(user, "license_status", None),
        "license_expires_at": expires.isoformat() if expires else None,
        "catalog": public_catalog(),
    }
