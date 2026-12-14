"""ESIDIS public-tender projection.

The NEPPS/ESIDIS supplier portal is login-oriented and does not expose the same
public search API shape as Diavgeia or KIMDIS. Publicly visible ESIDIS tender
identifiers are published through KIMDIS notices, so this module derives ESIDIS
records only from KIMDIS details that explicitly carry an electronic tender
number. No authenticated NEPPS data is guessed or fabricated.
"""
from __future__ import annotations

from datetime import datetime

from loguru import logger

from backend.core.crawler.kimdis import crawl_kimdis_notices, kimdis_tender_to_eshdis
from backend.models.tender import Tender


def _quality_score(tender: Tender) -> int:
    return (
        len(tender.description or "")
        + 120 * len(tender.cpv_codes or [])
        + (80 if tender.deadline else 0)
        + (80 if tender.estimated_value_eur is not None else 0)
        + (40 if tender.detail_fetched else 0)
    )


def _as_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item]
    if value:
        return [str(value)]
    return []


def _merge_projection(current: Tender, candidate: Tender) -> Tender:
    primary = candidate if _quality_score(candidate) > _quality_score(current) else current
    secondary = current if primary is candidate else candidate

    primary_extra = dict(primary.extra_metadata or {})
    secondary_extra = dict(secondary.extra_metadata or {})
    kimdis_adams = set(_as_list(primary_extra.get("kimdis_adams")))
    kimdis_adams.update(_as_list(secondary_extra.get("kimdis_adams")))
    kimdis_adams.update(_as_list(primary_extra.get("kimdis_adam")))
    kimdis_adams.update(_as_list(secondary_extra.get("kimdis_adam")))

    related_titles = []
    for tender in (primary, secondary):
        adam = (tender.extra_metadata or {}).get("kimdis_adam")
        title = tender.title
        if adam and title:
            related_titles.append({"adam": str(adam), "title": title})

    merged_extra = {**secondary_extra, **primary_extra}
    merged_extra["kimdis_adams"] = sorted(kimdis_adams)
    merged_extra["duplicate_projection_count"] = len(kimdis_adams) or 2
    if related_titles:
        deduped_titles: dict[str, dict[str, str]] = {}
        for item in related_titles:
            deduped_titles[item["adam"]] = item
        merged_extra["related_kimdis_notices"] = list(deduped_titles.values())

    return primary.model_copy(update={"extra_metadata": merged_extra})


def _dedupe_public_projections(tenders: list[Tender]) -> list[Tender]:
    by_source_id: dict[str, Tender] = {}
    duplicates = 0
    for tender in tenders:
        existing = by_source_id.get(tender.source_id)
        if existing is None:
            by_source_id[tender.source_id] = tender
            continue
        duplicates += 1
        by_source_id[tender.source_id] = _merge_projection(existing, tender)
    if duplicates:
        logger.warning(
            "ESIDIS public projection deduped {} duplicate KIMDIS-derived record(s)",
            duplicates,
        )
    return list(by_source_id.values())


async def crawl_eshdis_window(
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    days: int = 1,
    max_records: int = 50,
    trigger: str = "manual",
) -> list[Tender]:
    """Return public ESIDIS tenders proven by KIMDIS electronic-tender metadata."""
    kimdis_tenders = await crawl_kimdis_notices(
        since=since,
        until=until,
        days=days,
        max_records=max_records,
        max_pages=max(1, (max_records + 49) // 50),
        fetch_details=True,
        detail_limit=max_records,
    )
    eshdis_tenders: list[Tender] = []
    for tender in kimdis_tenders:
        projected = kimdis_tender_to_eshdis(tender)
        if projected is not None:
            eshdis_tenders.append(projected)
    unique_tenders = _dedupe_public_projections(eshdis_tenders)
    logger.info(
        "ESIDIS public projection: {} electronic tender(s) from {} KIMDIS notice(s) (raw={})",
        len(unique_tenders), len(kimdis_tenders), len(eshdis_tenders),
    )
    return unique_tenders
