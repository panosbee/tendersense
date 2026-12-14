"""Company capabilities — υπηρεσίες, πιστοποιητικά, έργα αναφοράς, εταίροι.

Φ2.1: το «εταιρικό προφίλ ικανοτήτων» που επιτρέπει σε μεγάλες εταιρείες
(integrators, πάροχοι υπηρεσιών) να μοντελοποιήσουν τι κάνουν πέρα από
SKU προϊόντα — και να το ρίξουν στο matching ως υπηρεσίες.
"""
from __future__ import annotations

from pydantic import BaseModel, Field

from backend.models.base import MongoModel, PyObjectId

MAX_SERVICES = 60
MAX_CERTIFICATIONS = 60
MAX_REFERENCES = 40
MAX_PARTNERS = 40


class CapabilityService(BaseModel):
    title: str
    description: str = ""
    cpv_codes: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class Certification(BaseModel):
    name: str
    issuer: str = ""
    expires: str = ""


class ReferenceProject(BaseModel):
    title: str
    authority: str = ""
    value_eur: float | None = None
    year: int | None = None
    summary: str = ""


class Partner(BaseModel):
    name: str
    vat: str = ""
    capabilities: str = ""


class CompanyCapabilities(MongoModel):
    user_id: PyObjectId
    services: list[CapabilityService] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)
    references: list[ReferenceProject] = Field(default_factory=list)
    partners: list[Partner] = Field(default_factory=list)
