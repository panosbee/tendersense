"""Tender enrichment via Jina Reader.

When a crawled tender has only a thin title (no description / no items / no
useful ``extra_metadata``), the matcher's semantic and rerank signals
collapse because there is nothing meaningful to embed.

This module fills the gap by fetching the public detail page through Jina
Reader and persisting the LLM-friendly result on ``Tender.enriched_text``.

Production rules:
- We only enrich tenders whose retrieval text is below
  :data:`MIN_USEFUL_TEXT_CHARS`.
- We never overwrite the original ``description`` from the crawler.
- Failures are logged and the failure counter is bumped, but we never
  retry inside the same matcher run.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from bson import ObjectId
from loguru import logger

from backend.core.web.local_fetch import fetch_web_text_async
from backend.db.mongo import get_db
from backend.models.tender import Tender


MIN_USEFUL_TEXT_CHARS = 200
MAX_ENRICHED_CHARS = 12_000


def _useful_text_length(t: Tender) -> int:
    chunks: list[str] = [t.title or "", t.description or "", t.enriched_text or ""]
    if t.items:
        chunks.extend(it.description or "" for it in t.items)
    extra = t.extra_metadata or {}
    for key in ("supply_category", "title_description", "summary"):
        v = extra.get(key)
        if isinstance(v, str):
            chunks.append(v)
    return sum(len((c or "").strip()) for c in chunks)


def needs_enrichment(t: Tender) -> bool:
    if not t.url:
        return False
    if t.enriched_text and len(t.enriched_text.strip()) >= MIN_USEFUL_TEXT_CHARS:
        return False
    return _useful_text_length(t) < MIN_USEFUL_TEXT_CHARS


async def enrich_tender_text(t: Tender) -> str:
    """Fetch the tender URL locally (SSRF-guarded) and persist the result.

    Returns the enriched text (possibly empty if the call failed). Never
    raises — failures are logged and counted on the document.
    """
    if not t.url or t.id is None:
        return t.enriched_text or ""
    text = await fetch_web_text_async(t.url)
    if not text:
        logger.warning(
            "tender enrichment: local fetch failed for tender={} url={}",
            t.source_id, t.url,
        )
        await get_db().tenders.update_one(
            {"_id": t.id},
            {"$inc": {"fetch_failures": 1}},
        )
        return t.enriched_text or ""

    if len(text) > MAX_ENRICHED_CHARS:
        text = text[:MAX_ENRICHED_CHARS]

    now = datetime.now(timezone.utc)
    await get_db().tenders.update_one(
        {"_id": t.id},
        {"$set": {
            "enriched_text": text,
            "enriched_at": now,
            "enriched_source_url": t.url,
            # Γ0: μόλις αποκτήσει κείμενο, ο εξαγωγέας αναγνωριστών πρέπει
            # να το ξαναπεράσει (ΟΠΣ/MIS/ΑΔΑ/ΑΔΑΜ — μία φορά, τώρα).
            "identifier_scan_at": None,
        }},
    )
    t.enriched_text = text
    t.enriched_at = now
    t.enriched_source_url = t.url
    logger.info(
        "tender enrichment: stored {} chars for tender={}",
        len(text), t.source_id,
    )
    return text


async def enrich_tenders_bulk(tenders: list[Tender], *, max_concurrent: int | None = None) -> int:
    """Enrich many tenders concurrently, skipping those that don't need it."""
    pending = [t for t in tenders if needs_enrichment(t)]
    if not pending:
        return 0
    if max_concurrent is None:
        from backend.config import get_settings
        max_concurrent = max(1, int(get_settings().enrichment_max_concurrent))
    sem = asyncio.Semaphore(max_concurrent)

    async def _one(t: Tender) -> int:
        async with sem:
            text = await enrich_tender_text(t)
            return 1 if text else 0

    results = await asyncio.gather(*[_one(t) for t in pending], return_exceptions=False)
    enriched = sum(results)
    logger.info(
        "tender enrichment: enriched {}/{} tenders (skipped {} as already-rich)",
        enriched, len(pending), len(tenders) - len(pending),
    )
    return enriched


__all__ = [
    "MIN_USEFUL_TEXT_CHARS",
    "needs_enrichment",
    "enrich_tender_text",
    "enrich_tenders_bulk",
]
