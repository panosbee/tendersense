"""Investment models — Phase 0 InvestSense skeleton.

AdvisoryClient + InvestmentMandate — και τα δύο **org-scoped** (org_id).
Τα υπόλοιπα (signals/opportunities/routes/assets) έρχονται σε Phase 1+.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId

ClientStatus = Literal["prospect", "active", "archived"]
MandateStatus = Literal["draft", "active", "paused", "closed"]


class AdvisoryClient(MongoModel):
    org_id: PyObjectId
    name: str = Field(min_length=1, max_length=200)
    vat: str | None = Field(default=None, max_length=20)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_email: str | None = Field(default=None, max_length=200)
    status: ClientStatus = "active"
    notes: str | None = Field(default=None, max_length=4000)


class InvestmentMandate(MongoModel):
    org_id: PyObjectId
    client_id: PyObjectId
    title: str = Field(min_length=1, max_length=300)
    sectors: list[str] = Field(default_factory=list)
    ticket_min_eur: float | None = Field(default=None, ge=0.0)
    ticket_max_eur: float | None = Field(default=None, ge=0.0)
    geographies: list[str] = Field(default_factory=list)
    status: MandateStatus = "draft"
    notes: str | None = Field(default=None, max_length=4000)


class CreateClientRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    vat: str | None = Field(default=None, max_length=20)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_email: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)


class UpdateClientRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    vat: str | None = Field(default=None, max_length=20)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_email: str | None = Field(default=None, max_length=200)
    status: ClientStatus | None = None
    notes: str | None = Field(default=None, max_length=4000)


class CreateMandateRequest(BaseModel):
    client_id: str = Field(min_length=24, max_length=24)
    title: str = Field(min_length=1, max_length=300)
    sectors: list[str] = Field(default_factory=list)
    ticket_min_eur: float | None = Field(default=None, ge=0.0)
    ticket_max_eur: float | None = Field(default=None, ge=0.0)
    geographies: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=4000)


class UpdateMandateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    sectors: list[str] | None = None
    ticket_min_eur: float | None = Field(default=None, ge=0.0)
    ticket_max_eur: float | None = Field(default=None, ge=0.0)
    geographies: list[str] | None = None
    status: MandateStatus | None = None
    notes: str | None = Field(default=None, max_length=4000)
