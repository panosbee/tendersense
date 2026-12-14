"""Tenant resolution — Host header → Organization (Phase 0 InvestSense).

ΚΑΝΟΝΑΣ ΑΣΦΑΛΕΙΑΣ: η απουσία org ΔΕΝ αλλάζει τίποτα — η πλατφόρμα
(tendersense.gr, www, 127.0.0.1, localhost) συνεχίζει ακριβώς όπως σήμερα.
Ο resolver χρησιμοποιείται ΜΟΝΟ από νέα investsense endpoints / middleware.

Cache: in-process TTL 60s (domain → org) ώστε να μην χτυπάμε τη Mongo σε κάθε
request· negative cache με envelope ώστε να θυμόμαστε και τα «δεν υπάρχει».
"""
from __future__ import annotations

from typing import Any

from loguru import logger

from backend.core.ttl_cache import ttl_cache_clear, ttl_get, ttl_set

_TTL_SEC = 60.0
_CACHE_PREFIX = "org:host:"


def normalize_host(host: str | None) -> str:
    """Καθαρίζει το Host header: πεζά, χωρίς port/trailing dot/κενά."""
    h = (host or "").strip().lower()
    if not h:
        return ""
    h = h.split(",")[0].strip()  # X-Forwarded-Host λίστες
    h = h.split(":")[0]           # port
    return h.rstrip(".")


async def resolve_org_by_host(host: str | None) -> dict[str, Any] | None:
    """Επιστρέφει το org του host ή None (πλατφόρμα/άγνωστο).

    Fail-open: οποιοδήποτε σφάλμα → None (ποτέ σπάσιμο request).
    """
    h = normalize_host(host)
    if not h:
        return None
    key = _CACHE_PREFIX + h
    cached = ttl_get(key)
    if cached is not None:
        return cached.get("org")
    try:
        from backend.db.repositories.organization_repo import find_by_domain

        doc = await find_by_domain(h)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tenancy: resolve failed for {}: {}", h, exc)
        return None
    ttl_set(key, {"org": doc}, _TTL_SEC)
    return doc


async def resolve_org_for_user(host: str | None, user_id: Any) -> dict[str, Any] | None:
    """Host org if the user is a member; otherwise the user's first org.

    If the Host maps to an org but the user is not a member, no fallback is
    allowed — that keeps tenant pages from silently using another org.
    """
    org = await resolve_org_by_host(host)
    if org is not None:
        try:
            from backend.db.repositories.organization_repo import is_member

            return org if await is_member(org["_id"], user_id) else None
        except Exception:  # noqa: BLE001
            return None
    try:
        from backend.db.repositories.organization_repo import list_orgs_for_user

        orgs = await list_orgs_for_user(user_id)
        return orgs[0] if orgs else None
    except Exception:  # noqa: BLE001
        return None


def invalidate_host_cache(host: str | None = None) -> None:
    """Καθαρίζει το cache — καλείται μετά από αλλαγές org/domains.

    (Το ttl_cache δεν έχει per-key delete· το clear είναι φθηνό — max 400
    entries και ξαναγεμίζει σε ms.)
    """
    ttl_cache_clear()
