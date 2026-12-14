"""License key model — manual issuance after invoicing (no Stripe)."""
from __future__ import annotations

import secrets
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from backend.core.billing.plans import PlanKey
from backend.models.base import MongoModel, PyObjectId, utcnow


KeyStatus = Literal["unused", "redeemed", "revoked"]


def generate_key() -> str:
    """Παράγει human-typeable κλειδί 4×4 chars (16 chars + 3 dashes).

    Format: TS-XXXX-XXXX-XXXX-XXXX  (uppercase A-Z + 0-9, χωρίς confusing chars)
    Παράδειγμα: TS-G7H2-K4M9-Q3R8-W5Z1
    """
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # χωρίς I,O,1,0
    parts = ["".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4)]
    return "TS-" + "-".join(parts)


class LicenseKey(MongoModel):
    key: str = Field(min_length=10, max_length=64)
    duration_days: int = Field(ge=1, le=3650)
    # Πλάνο που ξεκλειδώνει το κλειδί κατά το redeem (τιμολόγιο κατόπιν
    # αιτήματος — η τιμή προκύπτει από plans.get_plan().price_eur_month).
    plan: PlanKey = "starter"

    # Provenance
    created_by: PyObjectId | None = None     # admin user id
    created_for_email: EmailStr | None = None  # informational; ποιος θα το πάρει

    # Lifecycle
    status: KeyStatus = "unused"
    redeemed_by: PyObjectId | None = None
    redeemed_at: datetime | None = None

    # Billing trail
    invoice_number: str | None = None
    amount_eur: float | None = None
    notes: str | None = None


class IssueKeyRequest(BaseModel):
    duration_days: int = Field(default=30, ge=1, le=3650)
    plan: PlanKey = "starter"
    created_for_email: EmailStr | None = None
    invoice_number: str | None = Field(default=None, max_length=80)
    amount_eur: float | None = Field(default=None, ge=0.0)
    notes: str | None = Field(default=None, max_length=1000)


class RedeemKeyRequest(BaseModel):
    key: str = Field(min_length=5, max_length=64)


class AdminUserUpdate(BaseModel):
    """Manual override από τον admin — ξεκλείδωμα/extension χωρίς νέο key."""
    extend_days: int | None = Field(default=None, ge=1, le=3650)
    set_status: Literal["pending", "active", "expired", "revoked"] | None = None
    set_plan: PlanKey | None = None
    is_admin: bool | None = None
    fundsense_beta: bool | None = None
    segment: Literal["supplier", "institution"] | None = None
    license_admin_notes: str | None = Field(default=None, max_length=2000)
