"""Contracting authority model (hospital, ministry, municipality, etc.)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from backend.models.base import MongoModel

AuthorityType = Literal[
    "HOSPITAL", "MUNICIPALITY", "MINISTRY", "REGION",
    "UNIVERSITY", "PUBLIC_ENTERPRISE", "OTHER",
]


class SourceConfig(BaseModel):
    enabled: bool = False
    subdomain: str | None = None
    base_url: str | None = None
    organization_id: str | None = None
    last_scrape: datetime | None = None
    failures: int = 0


class ScrapeStats(BaseModel):
    total_tenders: int = 0
    last_24h: int = 0
    avg_per_week: float = 0.0


class ContractingAuthority(MongoModel):
    official_name: str
    short_name: str | None = None
    aliases: list[str] = Field(default_factory=list)
    type: AuthorityType
    region: str | None = None
    prefecture: str | None = None
    city: str | None = None

    isupplies: SourceConfig = Field(default_factory=SourceConfig)
    eshdis: SourceConfig = Field(default_factory=SourceConfig)
    diavgeia: SourceConfig = Field(default_factory=SourceConfig)
    kimdis: SourceConfig = Field(default_factory=SourceConfig)

    scrape_stats: ScrapeStats = Field(default_factory=ScrapeStats)
    active: bool = True
