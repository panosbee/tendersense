"""Διαύγεια API client — pricing intel from Greek government decisions.

Public Open Data API at ``https://diavgeia.gov.gr/luminapi/opendata/``.
No auth required for read.

We focus on award-type decisions, identified by their decisionType UIDs:

* ``Δ.1``  ΑΝΑΘΕΣΗ ΕΡΓΩΝ / ΠΡΟΜΗΘΕΙΩΝ / ΥΠΗΡΕΣΙΩΝ / ΜΕΛΕΤΩΝ
* ``Δ.2.1`` ΠΕΡΙΛΗΨΗ ΔΙΑΚΗΡΥΞΗΣ
* ``Δ.2.2`` ΚΑΤΑΚΥΡΩΣΗ
* ``Β.2.1`` ΕΓΚΡΙΣΗ ΔΑΠΑΝΗΣ

These carry awarded prices and contractor info — the goldmine for pricing
intelligence per spec §2.2 + §4.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential


BASE_URL = "https://diavgeia.gov.gr/luminapi/opendata"

# Decision type UIDs (per Διαύγεια Open Data API) that signal an award /
# committed expenditure with monetary value.
AWARD_DECISION_TYPE_UIDS = ["Δ.1", "Δ.2.1", "Δ.2.2", "Β.2.1"]

AWARD_DECISION_TYPE_LABELS = {
    "Δ.1": "ΑΝΑΘΕΣΗ ΕΡΓΩΝ / ΠΡΟΜΗΘΕΙΩΝ / ΥΠΗΡΕΣΙΩΝ / ΜΕΛΕΤΩΝ",
    "Δ.2.1": "ΠΕΡΙΛΗΨΗ ΔΙΑΚΗΡΥΞΗΣ",
    "Δ.2.2": "ΚΑΤΑΚΥΡΩΣΗ",
    "Β.2.1": "ΕΓΚΡΙΣΗ ΔΑΠΑΝΗΣ",
}


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=8),
    retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
    reraise=True,
)
async def _get(client: httpx.AsyncClient, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    r = await client.get(f"{BASE_URL}{path}", params=params or {})
    r.raise_for_status()
    return r.json()


async def search_awards(
    query: str,
    *,
    organization_id: str | None = None,
    size: int = 20,
    page: int = 0,
    award_only: bool = True,
    sort: str = "recent",
) -> dict[str, Any]:
    """Search Διαύγεια for decisions matching free-text query.

    Uses the documented simple search endpoint ``/opendata/search`` with the
    ``term`` parameter (full-text over subject + content + metadata).

    Args:
        query: Greek/English free text (e.g. ``"αναπνευστήρες"``).
        organization_id: Optional organization filter (Διαύγεια org code or
            latin name).
        size: Page size (capped at 50).
        page: 0-based page index.
        award_only: Restrict to award/expenditure decision types.
        sort: ``"recent"`` (default) or ``"relative"`` (relevance).

    Returns:
        ``{total, size, page, query, decisions: list[normalized]}``.
    """
    size = max(1, min(50, size))
    page = max(0, page)
    # Καθάρισε εισαγωγικά από το term — το Διαύγεια API απορρίπτει (400)
    # queries με «»/" μέσα στο όνομα φορέα (π.χ. Νοσοκομείο "Βενιζέλειο").
    clean_query = re.sub(r'["«»]', " ", query or "").strip()
    params: dict[str, Any] = {
        "term": clean_query,
        "page": page,
        "size": size,
        "sort": sort,
        "status": "published",
    }
    if award_only:
        # Διαύγεια accepts multiple values via Greek-semicolon (';') separator.
        params["type"] = ";".join(AWARD_DECISION_TYPE_UIDS)
    if organization_id:
        params["org"] = organization_id

    headers = {
        "Accept": "application/json",
        "User-Agent": "TenderSense/0.2 (+pricing-intel)",
    }
    try:
        async with httpx.AsyncClient(timeout=20.0, headers=headers, follow_redirects=True) as client:
            data = await _get(client, "/search", params)
    except Exception as e:
        logger.warning("diavgeia search failed for q={!r}: {}", query, e)
        raise

    raw_decisions = data.get("decisions") or []
    decisions = [_normalize_decision(d) for d in raw_decisions]
    info = data.get("info") or {}
    return {
        "total": int(info.get("total") or len(decisions)),
        "size": size,
        "page": page,
        "query": query,
        "decisions": decisions,
    }


async def get_decision(ada: str) -> dict[str, Any] | None:
    """Fetch one decision by ΑΔΑ identifier."""
    headers = {
        "Accept": "application/json",
        "User-Agent": "TenderSense/0.2 (+pricing-intel)",
    }
    try:
        async with httpx.AsyncClient(timeout=20.0, headers=headers, follow_redirects=True) as client:
            r = await client.get(f"{BASE_URL}/decisions/{ada}")
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return _normalize_decision(r.json())
    except Exception as e:
        logger.warning("diavgeia get_decision({}) failed: {}", ada, e)
        return None


def _parse_ts(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v / 1000, tz=timezone.utc)
        s = str(v).rstrip("Z")
        return datetime.fromisoformat(s).replace(tzinfo=timezone.utc) if "T" in s else None
    except Exception:
        return None


def _to_float(v: Any) -> float | None:
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _extract_amount_and_contractor(extra: dict[str, Any]) -> tuple[float | None, str, str | None, str | None]:
    """Pull awarded amount, currency, contractor name + AFM out of a decision.

    The location of these fields varies by decision type:

    * ``Δ.1`` / ``Δ.2.2``: ``awardAmount.amount`` + ``person[]`` (contractors)
    * ``Δ.2.1``:           ``estimatedAmount.amount`` (estimate, no contractor)
    * ``Β.2.1``:           ``sponsor[].expenseAmount.amount`` + ``sponsor[].sponsorAFMName``
    """
    amount: float | None = None
    currency = "EUR"
    contractor_name: str | None = None
    contractor_afm: str | None = None

    award = extra.get("awardAmount") or {}
    estimated = extra.get("estimatedAmount") or {}
    sponsors = extra.get("sponsor") or []
    persons = extra.get("person") or []

    if isinstance(award, dict) and award.get("amount") is not None:
        amount = _to_float(award.get("amount"))
        currency = award.get("currency") or currency
    elif sponsors and isinstance(sponsors, list):
        total = 0.0
        any_amount = False
        for s in sponsors:
            ea = (s or {}).get("expenseAmount") or {}
            v = _to_float(ea.get("amount"))
            if v is not None:
                total += v
                any_amount = True
                currency = ea.get("currency") or currency
        if any_amount:
            amount = total
        first = sponsors[0] or {}
        afm_name = first.get("sponsorAFMName") or {}
        contractor_name = afm_name.get("name") or contractor_name
        contractor_afm = afm_name.get("afm") or contractor_afm
    elif isinstance(estimated, dict) and estimated.get("amount") is not None:
        amount = _to_float(estimated.get("amount"))
        currency = estimated.get("currency") or currency

    if persons and not contractor_name:
        first = persons[0] or {}
        contractor_name = first.get("name")
        contractor_afm = first.get("afm")

    return amount, currency, contractor_name, contractor_afm


def _normalize_decision(d: dict[str, Any]) -> dict[str, Any]:
    """Flatten a Διαύγεια decision JSON into our domain shape."""
    extra = d.get("extraFieldValues") or {}
    decision_type_uid = d.get("decisionTypeId") or d.get("decisionTypeUid")

    amount, currency, contractor_name, contractor_afm = _extract_amount_and_contractor(extra)

    cpv = extra.get("cpv")
    if isinstance(cpv, list):
        cpv_value: Any = cpv
    elif cpv:
        cpv_value = [cpv]
    else:
        cpv_value = None

    ada = d.get("ada") or d.get("ADA")
    return {
        "ada": ada,
        "subject": d.get("subject") or "",
        "decision_type": AWARD_DECISION_TYPE_LABELS.get(decision_type_uid or "", decision_type_uid),
        "decision_type_uid": decision_type_uid,
        "organization_id": d.get("organizationId"),
        "organization_label": d.get("organizationLabel") or d.get("organizationName"),
        "unit_label": d.get("unitLabel") or d.get("unitName"),
        "issue_date": _parse_ts(d.get("issueDate") or d.get("submissionTimestamp")),
        "submission_ts": _parse_ts(d.get("submissionTimestamp")),
        "amount_eur": amount,
        "currency": currency,
        "contractor_name": contractor_name,
        "contractor_afm": contractor_afm,
        "cpv": cpv_value,
        "url": f"https://diavgeia.gov.gr/decision/view/{ada}" if ada else None,
        "document_url": d.get("documentUrl"),
        "raw": {
            "decisionTypeId": decision_type_uid,
            "versionId": d.get("versionId"),
            "status": d.get("status"),
        },
    }


def aggregate_pricing(decisions: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute pricing summary stats over a list of normalized decisions."""
    amounts = [
        d["amount_eur"]
        for d in decisions
        if isinstance(d.get("amount_eur"), (int, float)) and d["amount_eur"] > 0
    ]
    if not amounts:
        return {
            "count": len(decisions),
            "with_amount": 0,
            "min": None,
            "max": None,
            "avg": None,
            "median": None,
        }
    amounts_sorted = sorted(amounts)
    n = len(amounts_sorted)
    median = (
        amounts_sorted[n // 2]
        if n % 2 == 1
        else (amounts_sorted[n // 2 - 1] + amounts_sorted[n // 2]) / 2
    )
    return {
        "count": len(decisions),
        "with_amount": n,
        "min": min(amounts_sorted),
        "max": max(amounts_sorted),
        "avg": sum(amounts_sorted) / n,
        "median": median,
    }
