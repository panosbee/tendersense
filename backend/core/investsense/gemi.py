"""ΓΕΜΗ Open Data client — εταιρικά δεδομένα (throttled 7/min + cached).

Χρήσεις: lookup εταιρειών για το UI/agents (ανταγωνιστές, πελάτες, mandates).
Σεβασμός στο rate limit (7 req/min) με best-effort throttle + TTL cache 1h.
Fail-safe: None σε κάθε αποτυχία — ποτέ δεν ρίχνει τον caller.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.core.ttl_cache import ttl_get, ttl_set

_CACHE_TTL = 3600.0
_last_call = 0.0


async def _throttle(min_interval: float) -> None:
    """Process-local fallback; normal path is the shared Mongo limiter."""
    global _last_call
    now = time.monotonic()
    wait = min_interval - (now - _last_call)
    _last_call = max(now, _last_call + min_interval)
    if wait > 0:
        await asyncio.sleep(wait)


async def _shared_throttle(min_interval: float) -> None:
    """Cross-process GEMI rate gate (Mongo atomic lease).

    Web workers + scheduler must not independently consume the provider quota.
    Falls back to the local throttle if Mongo is unavailable.
    """
    interval = max(0.1, float(min_interval))
    try:
        from pymongo import ReturnDocument

        from backend.db.mongo import get_db

        db = get_db()
        while True:
            now = datetime.now(timezone.utc)
            await db["api_rate_limits"].update_one(
                {"_id": "gemi"},
                {"$setOnInsert": {"next_at": now, "created_at": now}},
                upsert=True,
            )
            got = await db["api_rate_limits"].find_one_and_update(
                {"_id": "gemi", "next_at": {"$lte": now}},
                {"$set": {"next_at": now + timedelta(seconds=interval)}},
                return_document=ReturnDocument.AFTER,
            )
            if got:
                return
            doc = await db["api_rate_limits"].find_one(
                {"_id": "gemi"}, {"next_at": 1})
            nxt = (doc or {}).get("next_at")
            if not isinstance(nxt, datetime):
                await asyncio.sleep(interval)
                continue
            if nxt.tzinfo is None:
                nxt = nxt.replace(tzinfo=timezone.utc)
            wait = (nxt - datetime.now(timezone.utc)).total_seconds()
            await asyncio.sleep(max(0.05, min(wait, interval * 2)))
    except Exception as exc:  # noqa: BLE001
        logger.debug("gemi shared throttle fallback: {}", exc)
        await _throttle(interval)


async def _get(path: str, params: dict[str, Any] | None = None) -> dict | None:
    from backend.config import get_settings

    s = get_settings()
    if not s.gemi_api_key:
        return None
    key = f"gemi:{path}:{sorted((params or {}).items())}"
    cached = ttl_get(key)
    if cached is not None:
        return cached.get("data")
    await _shared_throttle(60.0 / max(1, s.gemi_rate_per_min))
    try:
        import httpx

        async with httpx.AsyncClient(timeout=25, follow_redirects=True) as c:
            resp = await c.get(
                s.gemi_base_url.rstrip("/") + path,
                params=params or {},
                headers={"api_key": s.gemi_api_key})
        if resp.status_code == 404:
            ttl_set(key, {"data": None}, 300)
            return None
        if resp.status_code == 429:
            logger.warning("gemi rate limited for {}", path)
            return None
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        logger.warning("gemi {} failed: {}", path, exc)
        return None
    if isinstance(data, dict):
        ttl_set(key, {"data": data}, _CACHE_TTL)
    return data if isinstance(data, dict) else None


async def search_companies(*, afm: str | None = None,
                           name: str | None = None,
                           limit: int = 10) -> list[dict[str, Any]]:
    if not afm and not name:
        return []
    params: dict[str, Any] = {"resultsSize": min(max(1, int(limit)), 200)}
    if afm:
        params["afm"] = str(afm).strip()
    if name:
        params["name"] = str(name).strip()
    try:
        data = await _get("/companies", params)
    except Exception as exc:  # noqa: BLE001 — διπλή άμυνα (fail-safe contract)
        logger.warning("gemi search failed: {}", exc)
        return []
    if not data:
        return []
    return list(data.get("searchResults") or [])


async def get_company(ar_gemi: str) -> dict | None:
    try:
        return await _get(f"/companies/{str(ar_gemi).strip()}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("gemi get_company failed: {}", exc)
        return None


async def get_company_by_afm(afm: str, ar_gemi: str | None = None
                            ) -> dict | None:
    target = str(afm).strip()
    if ar_gemi:
        return await get_company(str(ar_gemi))
    for item in await search_companies(afm=target, limit=5):
        if str(item.get("afm")) == target:
            return await get_company(str(item.get("arGemi") or ""))
    return None


async def get_documents(ar_gemi: str) -> dict[str, Any] | None:
    """Έγγραφα μερίδας: decision[] (αποφάσεις/ισολογισμοί!) + publication[]."""
    return await _get(f"/companies/{str(ar_gemi).strip()}/documents")


async def download_document(url: str, *, max_bytes: int = 20_000_000
                            ) -> bytes | None:
    """Κατέβασμα αρχείου (PDF) από το ΓΕΜΗ — throttled, fail-safe.

    Το ``url`` προέρχεται από τα πεδία των documents (assemblyDecisionUrl).
    """
    from backend.config import get_settings

    s = get_settings()
    if not s.gemi_api_key:
        return None
    if not str(url).startswith("http"):
        url = s.gemi_base_url.rstrip("/") + str(url)
    await _shared_throttle(60.0 / max(1, s.gemi_rate_per_min))
    try:
        import httpx

        async with httpx.AsyncClient(timeout=90, follow_redirects=True) as c:
            resp = await c.get(url, headers={"api_key": s.gemi_api_key})
        resp.raise_for_status()
        if len(resp.content) > max_bytes:
            logger.warning("gemi download too large: {} bytes",
                           len(resp.content))
            return None
        return resp.content
    except Exception as exc:  # noqa: BLE001
        logger.warning("gemi download failed: {}", exc)
        return None


def normalize_company(doc: dict[str, Any]) -> dict[str, Any]:
    """Χρήσιμα πεδία για UI/agents (μικρό response, χωρίς εσωτερικά ids)."""
    cap = (doc.get("capital") or [{}])[0] if doc.get("capital") else {}
    return {
        "ar_gemi": str(doc.get("arGemi") or ""),
        "afm": doc.get("afm"),
        "name": doc.get("coNameEl"),
        "titles": (doc.get("coTitlesEl") or [])[:5],
        "legal_type": (doc.get("legalType") or {}).get("descr"),
        "status": (doc.get("status") or {}).get("descr"),
        "is_active": (doc.get("status") or {}).get("isActive"),
        "municipality": (doc.get("municipality") or {}).get("descr"),
        "prefecture": (doc.get("prefecture") or {}).get("descr"),
        "city": doc.get("city"),
        "address": " ".join(str(x) for x in
                            (doc.get("street"), doc.get("streetNumber"))
                            if x) or None,
        "zip": doc.get("zipCode"),
        "url": doc.get("url"),
        "email": doc.get("email"),
        "phone": doc.get("phone"),
        "incorporation_date": doc.get("incorporationDate"),
        "objective": (str(doc.get("objective") or "")[:600]) or None,
        "capital_eur": cap.get("capitalStock"),
        "kad": [((a.get("activity") or {}).get("id"))
                for a in (doc.get("activities") or [])][:20],
        "persons": [{
            "name": p.get("personName") or p.get("businessName"),
            "role": p.get("role"),
            "pct": p.get("percentage"),
        } for p in (doc.get("persons") or [])][:15],
        "is_branch": doc.get("isBranch"),
    }
