"""Organization (tenant) model — Phase 0 InvestSense.

Ένα Organization = μία εγκατάσταση/πελάτης:
- ``edition``: tender (πλατφόρμα) | funding (+FundSense) | advisor (+InvestSense)
- ``domains``: εγκεκριμένα hostnames (π.χ. halden.tendersense.gr,
  invest.halden.gr) — ο tenant resolver τα αντιστοιχίζει σε org.
- ΧΩΡΙΣ org (Host εκτός λίστας) = η τρέχουσα πλατφόρμα — ΜΗΔΕΝ αλλαγή.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from backend.models.base import MongoModel, PyObjectId, utcnow  # noqa: F401

Edition = Literal["tender", "funding", "advisor"]
OrgStatus = Literal["active", "suspended"]

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,38}[a-z0-9]$")

# Δεσμευμένα hostnames/ slugs — δεν δίνονται σε πελάτες (ασφάλεια + DNS).
RESERVED_SLUGS = frozenset({
    "www", "app", "api", "admin", "demo", "mail", "smtp", "imap", "ftp",
    "static", "cdn", "assets", "status", "docs", "support", "help",
    "tendersense", "fundsense", "investsense", "authority", "billing",
    "portal", "dashboard", "test", "staging", "dev", "internal",
})


def normalize_domain(value: str) -> str:
    """Lowercase hostname χωρίς port/trailing dot/σχήμα."""
    d = (value or "").strip().lower()
    for prefix in ("https://", "http://"):
        if d.startswith(prefix):
            d = d[len(prefix):]
    d = d.split("/")[0].split(":")[0].rstrip(".")
    return d


class Organization(MongoModel):
    slug: str = Field(min_length=3, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    edition: Edition = "tender"
    status: OrgStatus = "active"
    domains: list[str] = Field(default_factory=list)
    owner_user_id: PyObjectId | None = None
    contact_email: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if not SLUG_RE.match(v):
            raise ValueError(
                "slug: 3-40 χαρακτήρες, a-z/0-9/-, αρχίζει με γράμμα, "
                "τελειώνει με γράμμα ή αριθμό")
        if v in RESERVED_SLUGS:
            raise ValueError(f"slug '{v}' είναι δεσμευμένο")
        return v

    @field_validator("domains")
    @classmethod
    def _normalize_domains(cls, v: list[str]) -> list[str]:
        seen: list[str] = []
        for item in v or []:
            d = normalize_domain(item)
            if d and d not in seen:
                seen.append(d)
        return seen


class CreateOrganizationRequest(BaseModel):
    slug: str = Field(min_length=3, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    edition: Edition = "tender"
    domains: list[str] = Field(default_factory=list)
    contact_email: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=2000)
