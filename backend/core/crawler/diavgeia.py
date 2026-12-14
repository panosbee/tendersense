"""Diavgeia (Πρόγραμμα Διαύγεια) crawler.

The Greek Transparency Programme exposes every public-sector decision via a
public REST API at https://diavgeia.gov.gr/luminapi/api/.

We crawl decision type ``Δ.2.1`` (ΠΕΡΙΛΗΨΗ ΔΙΑΚΗΡΥΞΗΣ / ΔΙΑΚΗΡΥΞΗ — από
01/10/2025) which corresponds to procurement notices published by *every*
contracting authority that is bound by Law 3861/2010 — i.e. essentially the
whole Greek public sector (~5,400 organisations).

Two phases:

1. ``search_decisions`` walks the paged search endpoint with a date range and
   yields lightweight summaries.
2. ``fetch_decision_detail`` retrieves the full record for a single ΑΔΑ — the
   detail call is where the procurement-specific ``extraFieldValues`` live
   (CPV codes, estimated amount, contract type, award criterion).

The two are combined by :func:`crawl_diavgeia` which produces a list of
:class:`backend.models.tender.Tender` instances ready to be persisted by the
existing pipeline.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

import httpx
from loguru import logger

from backend.models.tender import Tender, TenderAttachment

DIAVGEIA_BASE = "https://diavgeia.gov.gr/luminapi/api"
# Διαύγεια indexes decisionType by label (uid lookups are rejected as invalid
# query syntax).  Δ.2.1 maps to the unified post-Oct-2025 procurement type:
DECISION_TYPE_PROCUREMENT = (
    "ΠΕΡΙΛΗΨΗ ΔΙΑΚΗΡΥΞΗΣ / ΔΙΑΚΗΡΥΞΗ (ΑΠΟ 1.10.2025)"
)

# How many results the search endpoint will return per request.  Diavgeia
# enforces a hard cap of 100 per page regardless of the requested ``size``.
SEARCH_PAGE_SIZE = 100
SEARCH_MAX_PAGES = 1000  # safety net (=> up to 100k records per sweep)

DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
DEFAULT_HEADERS = {
    "Accept": "application/json",
    "User-Agent": "TenderSense/1.0 (+https://tendersense.gr)",
}
EXPECTED_HTTP_ERRORS = (
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
)
RETRY_ATTEMPTS = 4


# ── helpers ─────────────────────────────────────────────────────────────────
def _to_dt(value: Any) -> datetime | None:
    """Diavgeia returns timestamps either as epoch-millis or as
    ``"DD/MM/YYYY HH:MM:SS"`` strings depending on the endpoint.  Normalise
    both into a timezone-aware UTC ``datetime``.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # epoch milliseconds
        try:
            return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        # "DD/MM/YYYY HH:MM:SS"
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


async def _get_with_retries(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    label: str,
) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            # Στο retry επιβάλλουμε «Connection: close» — η αποτυχημένη
            # σύνδεση του pool μπορεί να είναι δηλητηριασμένη (RemoteProtocol
            # disconnects) και απλό retry ξαναπέφτει πάνω της.
            headers = {"Connection": "close"} if attempt > 1 else None
            return await client.get(url, params=params, headers=headers)
        except EXPECTED_HTTP_ERRORS as exc:
            last_exc = exc
            if attempt >= RETRY_ATTEMPTS:
                raise
            logger.warning(
                "Diavgeia {} transient error attempt {}/{}: {}: {}",
                label, attempt, RETRY_ATTEMPTS, type(exc).__name__, exc,
            )
            await asyncio.sleep(min(8.0, 0.6 * (2 ** (attempt - 1))))
    raise last_exc or RuntimeError(f"Diavgeia {label} request did not complete")


def _date_range_query(
    decision_type_label: str,
    since: datetime,
    until: datetime,
) -> str:
    ds = since.strftime("%Y-%m-%dT%H:%M:%S")
    de = until.strftime("%Y-%m-%dT%H:%M:%S")
    return (
        f'decisionType:"{decision_type_label}" AND '
        f"submissionTimestamp:[DT({ds}) TO DT({de})]"
    )


# ── HTTP layer ──────────────────────────────────────────────────────────────
@dataclass
class DiavgeiaSummary:
    """Lightweight result returned by the search endpoint."""

    ada: str
    subject: str
    organization_uid: str | None
    organization_label: str | None
    organization_latin_name: str | None
    decision_type_uid: str | None
    submission_timestamp: datetime | None
    issue_date: datetime | None
    document_url: str | None


def _parse_summary(item: dict[str, Any]) -> DiavgeiaSummary | None:
    ada = item.get("ada")
    if not ada:
        return None
    org = item.get("organization") or {}
    dtype = item.get("decisionType") or {}
    return DiavgeiaSummary(
        ada=ada,
        subject=item.get("subject") or "",
        organization_uid=org.get("uid"),
        organization_label=org.get("label"),
        organization_latin_name=org.get("latinName"),
        decision_type_uid=dtype.get("uid"),
        submission_timestamp=_to_dt(item.get("submissionTimestamp")),
        issue_date=_to_dt(item.get("issueDate")),
        document_url=item.get("documentUrl"),
    )


async def search_decisions(
    *,
    since: datetime,
    until: datetime,
    decision_type_label: str = DECISION_TYPE_PROCUREMENT,
    page_size: int = SEARCH_PAGE_SIZE,
    max_pages: int = SEARCH_MAX_PAGES,
    client: httpx.AsyncClient | None = None,
) -> list[DiavgeiaSummary]:
    """Walk the search endpoint with pagination and return every match."""
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
        )

    summaries: list[DiavgeiaSummary] = []
    try:
        q = _date_range_query(decision_type_label, since, until)
        page = 0
        while page < max_pages:
            params = {
                "q": q,
                "size": page_size,
                "page": page,
                "sort": "recent",
            }
            r = await _get_with_retries(
                client,
                f"{DIAVGEIA_BASE}/search",
                params=params,
                label=f"search page {page}",
            )
            if r.status_code != 200:
                logger.warning(
                    "Diavgeia search returned {} on page {} for {}..{}: {}",
                    r.status_code, page,
                    since.date(), until.date(), r.text[:200],
                )
                break
            data = r.json()
            decisions = data.get("decisions") or []
            for item in decisions:
                s = _parse_summary(item)
                if s is not None:
                    summaries.append(s)
            total = (data.get("info") or {}).get("total") or 0
            received = (page + 1) * page_size
            logger.debug(
                "Diavgeia page {}: {} results (cumulative {} / total {})",
                page, len(decisions), len(summaries), total,
            )
            if len(decisions) < page_size or received >= total:
                break
            page += 1
    finally:
        if own_client:
            await client.aclose()

    return summaries


async def fetch_decision_detail(
    ada: str,
    *,
    client: httpx.AsyncClient,
) -> dict[str, Any] | None:
    """Fetch the full record for a single ΑΔΑ (includes extraFieldValues)."""
    r = await _get_with_retries(
        client,
        f"{DIAVGEIA_BASE}/decisions/{ada}",
        label=f"detail {ada}",
    )
    if r.status_code != 200:
        logger.warning(
            "Diavgeia detail {} -> {}: {}", ada, r.status_code, r.text[:160]
        )
        return None
    try:
        return r.json()
    except ValueError as e:
        logger.warning("Diavgeia detail {} non-JSON: {}", ada, e)
        return None


# ── Tender mapping ──────────────────────────────────────────────────────────
def _extract_estimated_value(extra: dict[str, Any]) -> float | None:
    amt = extra.get("estimatedAmount")
    if isinstance(amt, dict):
        v = amt.get("amount")
        if isinstance(v, (int, float)):
            return float(v)
    if isinstance(amt, (int, float)):
        return float(amt)
    return None


def _extract_cpv_codes(extra: dict[str, Any]) -> list[str]:
    codes = extra.get("cpv") or []
    if isinstance(codes, str):
        codes = [codes]
    return [str(c).strip() for c in codes if str(c).strip()]


def _extract_deadline(extra: dict[str, Any]) -> datetime | None:
    """Try common Diavgeia extraFieldValues keys that carry the bid deadline."""
    for key in (
        "submissionDeadlineDate",
        "submissionDeadline",
        "deadlineDate",
        "tenderDeadline",
        "contestDeadline",
        "bidEndDate",
        "offerDeadline",
    ):
        val = extra.get(key)
        if val is not None:
            dt = _to_dt(val)
            if dt:
                return dt
    return None


def _build_extra_metadata(
    summary: DiavgeiaSummary,
    extra: dict[str, Any],
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ada": summary.ada,
        "organization_uid": summary.organization_uid,
        "organization_latin_name": summary.organization_latin_name,
    }
    keep = (
        "contestProgressType",
        "manifestSelectionCriterion",
        "manifestContractType",
        "orgBudgetCode",
        "documentType",
    )
    for k in keep:
        v = extra.get(k)
        if v is not None and v != "":
            out[k] = v
    return out


def _summary_to_tender(
    summary: DiavgeiaSummary,
    detail: dict[str, Any] | None,
) -> Tender:
    extra = (detail or {}).get("extraFieldValues") or {}
    estimated = _extract_estimated_value(extra)
    cpv = _extract_cpv_codes(extra)

    title = (summary.subject or "").strip() or f"Διακήρυξη {summary.ada}"
    title_short = title if len(title) <= 280 else title[:277] + "..."

    description_parts: list[str] = []
    if title and title != title_short:
        description_parts.append(title)
    if summary.organization_label:
        description_parts.append(f"Φορέας: {summary.organization_label}")
    if extra.get("manifestContractType"):
        description_parts.append(f"Είδος σύμβασης: {extra['manifestContractType']}")
    if extra.get("contestProgressType"):
        description_parts.append(f"Διαδικασία: {extra['contestProgressType']}")
    if extra.get("manifestSelectionCriterion"):
        description_parts.append(f"Κριτήριο: {extra['manifestSelectionCriterion']}")

    document_url = (detail or {}).get("documentUrl") or summary.document_url
    attachments: list[TenderAttachment] = []
    if document_url:
        attachments.append(
            TenderAttachment(
                filename=f"{summary.ada}.pdf",
                url=document_url,
            )
        )

    detail_fetched = detail is not None
    last_detail_fetch_at = datetime.now(timezone.utc) if detail_fetched else None

    return Tender(
        source="diavgeia",
        source_id=summary.ada,
        authority_id=None,
        authority_name=summary.organization_label or "Άγνωστος Φορέας",
        authority_subdomain=summary.organization_latin_name,
        title=title_short,
        description="\n".join(description_parts),
        cpv_codes=cpv,
        items=[],
        status="active",
        estimated_value_eur=estimated,
        published_at=summary.submission_timestamp or summary.issue_date,
        deadline=_extract_deadline(extra),  # populated when extraFieldValues has it
        url=document_url,
        attachments=attachments,
        extra_metadata=_build_extra_metadata(summary, extra),
        detail_fetched=detail_fetched,
        last_detail_fetch_at=last_detail_fetch_at,
    )


# ── Public crawl entrypoint ─────────────────────────────────────────────────
async def crawl_diavgeia(
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    days: int = 1,
    fetch_details: bool = True,
    detail_concurrency: int = 8,
    max_details: int | None = None,
    max_pages: int = SEARCH_MAX_PAGES,
) -> list[Tender]:
    """End-to-end Diavgeia procurement crawl.

    Args:
        since/until: explicit date window; if omitted we crawl the last
            ``days`` days up to *now*.
        fetch_details: when True (default) every notice is enriched with
            ``extraFieldValues`` (budget, CPV, contract type) via the detail
            endpoint.  Disable for a faster but lighter sweep.
        detail_concurrency: number of in-flight detail requests.
        max_pages: hard cap on search pagination (safety net).
    """
    until = until or datetime.now(timezone.utc)
    since = since or (until - timedelta(days=days))
    logger.info(
        "Diavgeia crawl: {} → {} (details={})",
        since.isoformat(), until.isoformat(), fetch_details,
    )

    async with httpx.AsyncClient(
        timeout=DEFAULT_TIMEOUT,
        headers=DEFAULT_HEADERS,
        follow_redirects=True,
    ) as client:
        summaries = await search_decisions(
            since=since,
            until=until,
            client=client,
            max_pages=max_pages,
        )
        logger.info("Diavgeia: {} procurement notices in window", len(summaries))

        details: dict[str, dict[str, Any] | None] = {}
        if fetch_details and summaries:
            budgeted = summaries
            if max_details is not None and len(summaries) > max_details:
                budgeted = summaries[:max_details]
                logger.info(
                    "Diavgeia: detail budget {}/{} — τα υπόλοιπα θα εμπλουτιστούν "
                    "από το enrich_details job",
                    len(budgeted), len(summaries),
                )
            sem = asyncio.Semaphore(detail_concurrency)

            async def _one(ada: str) -> None:
                async with sem:
                    try:
                        details[ada] = await fetch_decision_detail(ada, client=client)
                    except Exception as e:  # network / parse errors per record
                        logger.warning("Diavgeia detail {} failed: {}", ada, e)
                        details[ada] = None

            await asyncio.gather(*[_one(s.ada) for s in budgeted])

    tenders = [_summary_to_tender(s, details.get(s.ada)) for s in summaries]
    return tenders


# ── Utility: dedup helper used by the indexing layer ────────────────────────
def diavgeia_source_ids(tenders: Iterable[Tender]) -> list[str]:
    """Return the ΑΔΑ identifiers carried by the given Diavgeia tenders."""
    return [t.source_id for t in tenders if t.source == "diavgeia"]
