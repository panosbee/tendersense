"""Constants and shared helpers for link hypotheses."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from backend.core.investsense.darkweb_linking import _norm, is_generic_entity
from backend.core.investsense.findings.models import (
    now_utc,
    stable_hash,
)
from backend.core.investsense.findings.models import (
    serialize_finding as serialize_hypothesis,
)

COLLECTION = "link_hypotheses"

HYPOTHESIS_TYPES = (
    "new_entity_old_network",
    "revolving_door",
    "shared_ownership",
    "authority_rotation",
)
STATUSES = ("proposed", "needs_review", "verified", "rejected")

RELATIONS = (
    "vehicle",
    "parent",
    "subsidiary",
    "affiliate",
    "related_party",
    "consortium",
    "revolving_network",
    "unrelated",
    "unknown",
)

GENERIC_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com",
    "icloud.com", "proton.me", "protonmail.com", "aol.com", "mail.com",
}

_PHONE_RE = re.compile(r"\d+")


def dedup_key(hypothesis_type: str, target_vat: str, candidate_vat: str) -> str:
    return f"{hypothesis_type}:{target_vat}:{candidate_vat}"


def person_names(company: dict) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for person in ((company.get("gemi") or {}).get("persons") or []):
        if not isinstance(person, dict):
            continue
        name = str(person.get("name") or "").strip()
        key = _norm(name)
        if len(key) < 4 or is_generic_entity(name) or key in seen:
            continue
        seen.add(key)
        out.append(name)
    return out


def person_map(company: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for person in ((company.get("gemi") or {}).get("persons") or []):
        if not isinstance(person, dict):
            continue
        name = str(person.get("name") or "").strip()
        key = _norm(name)
        if len(key) < 4 or is_generic_entity(name):
            continue
        out.setdefault(key, person)
    return out


def domain_of(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    try:
        host = (urlparse(raw).hostname or "").lower().strip(".")
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    if host in GENERIC_DOMAINS or len(host) < 4:
        return ""
    return host


def phone_digits(phone: str) -> str:
    digits = "".join(_PHONE_RE.findall(str(phone or "")))
    return digits[-10:] if len(digits) >= 10 else ""


def address_key(profile: dict | None) -> str:
    profile = profile or {}
    street = str(profile.get("street") or "").strip()
    number = str(profile.get("street_number") or "").strip()
    city = str(profile.get("city") or "").strip()
    if not street or not city:
        return ""
    return _norm(f"{street} {number} {city}")


def profile_facts(profile: dict | None) -> dict:
    profile = profile or {}
    return {
        "city": str(profile.get("city") or "").strip(),
        "address": address_key(profile),
        "domain": domain_of(str(profile.get("url") or "")),
        "phone": phone_digits(str(profile.get("phone") or "")),
        "legal_type": str(profile.get("legal_type") or "").strip(),
    }


def context_hash(*parts) -> str:
    return stable_hash(*parts)[:40]


__all__ = [
    "COLLECTION",
    "GENERIC_DOMAINS",
    "HYPOTHESIS_TYPES",
    "RELATIONS",
    "STATUSES",
    "address_key",
    "context_hash",
    "dedup_key",
    "domain_of",
    "now_utc",
    "person_map",
    "person_names",
    "phone_digits",
    "profile_facts",
    "serialize_hypothesis",
    "stable_hash",
]
