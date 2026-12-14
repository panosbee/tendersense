"""Purchase requests — αιτήματα αγοράς πακέτου από τον πελάτη.

Lifecycle:
  pending     → ο πελάτης το υπέβαλε, περιμένει πληρωμή/admin action
  fulfilled   → ο admin εξέδωσε κλειδί (key_id)
  cancelled   → ακυρώθηκε (από πελάτη ή admin)
"""
from __future__ import annotations

from typing import Literal

from bson import ObjectId
from pydantic import BaseModel, Field

from backend.models.base import MongoModel


PurchaseStatus = Literal["pending", "fulfilled", "cancelled"]


class PurchaseRequest(MongoModel):
    user_id: ObjectId
    user_email: str
    user_company: str
    user_phone: str | None = None
    package_code: str           # π.χ. "PKG_1M"
    package_label: str          # human readable snapshot
    package_months: int
    package_price_eur: float
    plan: str = "starter"       # starter|pro (self-serve)· legacy docs → starter
    status: PurchaseStatus = "pending"
    issued_key_id: ObjectId | None = None
    issued_key: str | None = None       # plaintext snapshot για admin convenience
    invoice_number: str | None = None
    admin_notes: str | None = None


class CreatePurchaseRequest(BaseModel):
    package_code: str = Field(min_length=3, max_length=20)
    plan: str = Field(default="starter", max_length=20)


class FulfillPurchaseRequest(BaseModel):
    invoice_number: str | None = Field(default=None, max_length=60)
    admin_notes: str | None = Field(default=None, max_length=2000)
