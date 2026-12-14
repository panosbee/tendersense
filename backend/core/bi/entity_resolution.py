"""Entity resolution — ΓΕΜΗ enrichment για τους αναδόχους ΚΗΜΔΗΣ.

Το ΑΦΜ ενώνει: βρώμικα ονόματα αναδόχων σε όλες τις συλλογές γίνονται
κανονικοποιημένα προφίλ εταιρειών (νομική μορφή, έδρα, κατάσταση) —
προϋπόθεση για σωστά market share / competitor profiles.
"""
from __future__ import annotations

import time
from typing import Any

import httpx
from loguru import logger

from backend.core.crawler import gemi
from backend.db.repositories import company_repo


async def resolve_afm(afm: str) -> tuple[bool, bool]:
    """Return (resolved, permanent_not_found). 429/timeouts are not cached."""
    try:
        profile = await gemi.lookup_afm(afm)
    except httpx.HTTPStatusError as exc:
        permanent = exc.response.status_code == 404
        logger.warning("gemi lookup failed for {}: {}", afm, exc)
        return False, permanent
    except Exception as exc:  # noqa: BLE001
        logger.warning("gemi lookup failed for {}: {}", afm, exc)
        return False, False
    if not profile:
        return False, True
    await company_repo.save_profile(profile)
    return True, False


async def sweep_entity_resolution(limit: int = 60,
                                  budget_sec: float = 600.0) -> dict[str, Any]:
    """Resolve a bounded batch of companies without profiles.

    GEMI is rate-limited and some AFMs return 404. The old job tried 200
    candidates sequentially and was killed by the outer 900s timeout, so it
    never produced a successful run. This returns a successful partial batch
    instead.
    """
    from backend.config import get_settings
    settings = get_settings()
    if not settings.gemi_api_key:
        return {"skipped": "gemi_not_configured", "candidates": 0,
                "processed": 0, "resolved": 0, "not_found": 0}

    afms = await company_repo.afms_without_profile(limit=limit)
    started = time.monotonic()
    resolved = 0
    not_found = 0
    processed = 0
    stopped = False
    for afm in afms:
        if time.monotonic() - started >= budget_sec:
            stopped = True
            break
        processed += 1
        ok, permanent = await resolve_afm(afm)
        if ok:
            resolved += 1
            await company_repo.clear_miss(afm)
        else:
            not_found += 1
            if permanent:
                await company_repo.mark_miss(afm)
    if processed:
        logger.info(
            "entity resolution: processed={} resolved={} not_found={} "
            "candidates={} stopped={}",
            processed, resolved, not_found, len(afms), stopped,
        )
    return {
        "candidates": len(afms),
        "processed": processed,
        "resolved": resolved,
        "not_found": not_found,
        "stopped": stopped,
    }
