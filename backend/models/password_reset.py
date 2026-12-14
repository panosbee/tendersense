"""Password reset tokens.

Δεν στέλνουμε email αυτόματα (no SMTP). Αντί γι' αυτό ο admin βλέπει το
αίτημα στο panel, αντιγράφει το reset link και το στέλνει στον πελάτη
χειροκίνητα (email/τηλέφωνο/Viber/ό,τι θέλει).

Lifecycle:
  pending  → δημιουργήθηκε, περιμένει χρήση
  used     → ο χρήστης άλλαξε τον κωδικό
  expired  → πέρασε το ttl_hours χωρίς χρήση (lazy check)
"""
from __future__ import annotations

import secrets
from typing import Literal

from bson import ObjectId
from pydantic import BaseModel, EmailStr, Field

from backend.models.base import MongoModel


ResetStatus = Literal["pending", "used", "expired"]
TOKEN_TTL_HOURS = 24


class PasswordResetRequest(MongoModel):
    user_id: ObjectId
    user_email: str
    user_company: str | None = None
    token: str                          # url-safe random, 48 chars
    status: ResetStatus = "pending"
    expires_at: object                  # datetime
    used_at: object | None = None       # datetime
    ip_address: str | None = None       # για audit


class ForgotPasswordPayload(BaseModel):
    email: EmailStr


class ResetPasswordPayload(BaseModel):
    token: str = Field(min_length=20, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


def generate_reset_token() -> str:
    """48-χαρακτήρες url-safe (288 bits entropy)."""
    return secrets.token_urlsafe(36)
