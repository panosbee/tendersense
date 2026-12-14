"""ΚΗΜΔΗΣ Open Data API client — δωρεάν, CC BY 4.0, 350 req/min.

Επίσημη πηγή των δημόσιων συμβάσεων (ΑΔΑΜ): Αιτήματα (REQ), Προκηρύξεις
(PROC), Αναθέσεις (AWRD), Συμβάσεις (SYMV) και Εντολές Πληρωμής (PAY).

Αντικαθιστά σταδιακά τον JSF scraper (kimdis.py) — το Open Data API δίνει
δομημένα: αναδόχους με ΑΦΜ, διάρκειες συμβάσεων, ποσότητες/τιμές ανά
αντικείμενο, και την αλυσίδα ΑΔΑΜ (request→auction→contract→payment).

Σημειώσεις από live δοκιμές:
- POST /khmdhs-opendata/{contract,payment,auction,...}?page=N
- Search window μέχρι 180 ημέρες (το API κόβει μόνο του)
- contracts/payments είναι γρήγορα (~0.5s), auctions αργά (~60s) —
  τα auctions τα τραβάμε μόνο incremental, ποτέ σε deep backfill.
"""
from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator

import httpx
from loguru import logger

from backend.config import get_settings

BASE_URL = "https://cerpp.eprocurement.gov.gr/khmdhs-opendata"

KINDS = ("request", "notice", "auction", "contract", "payment")

# Συντηρητικό όριο (το API επιτρέπει 350/min· 150/min είναι ασφαλές και
# γρήγορο — τα παράλληλα backfill processes μοιράζονται το όριο de facto).
_REQ_PER_MIN = 150
_TIMEOUT_BASE = 60.0
_TIMEOUT_AUCTION = 120.0
_MAX_RETRIES = 5
_MAX_WINDOW_DAYS = 180
_PAGE_SIZE = 50


class _RateGate:
    """Minimum interval between two requests (simple async gate)."""

    def __init__(self, per_min: int) -> None:
        self.min_interval = 60.0 / max(1, per_min)
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            wait_for = self.min_interval - (now - self._last)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last = time.monotonic()


_rate_gate = _RateGate(_REQ_PER_MIN)


def _client() -> httpx.AsyncClient:
    settings = get_settings()
    return httpx.AsyncClient(
        base_url=BASE_URL,
        verify=False,  # το κρατικό endpoint έχει προβληματική αλυσίδα TLS
        timeout=httpx.Timeout(_TIMEOUT_BASE),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": settings.crawler_user_agent,
        },
        follow_redirects=True,
    )


async def search_kind(
    kind: str,
    body: dict[str, Any],
    *,
    page: int = 0,
    timeout: float | None = None,
) -> dict[str, Any]:
    """One POST search call. Returns the decoded JSON body.

    Ανθεκτικό σε 429: μεγάλο backoff και ΠΟΛΛΕΣ προσπάθειες — τα παράλληλα
    processes (scheduler + manual) μπορεί να ξεπεράσουν προσωρινά το όριο
    του κρατικού API· αντί να πεθάνουμε, περιμένουμε και ξαναδοκιμάζουμε.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown kind: {kind}")
    async with _client() as client:
        for attempt in range(_MAX_RETRIES):
            await _rate_gate.wait()
            try:
                r = await client.post(f"/{kind}", params={"page": page}, json=body, timeout=timeout)
                if r.status_code == 429:
                    wait = 20 + attempt * 20
                    logger.warning("kimdis opendata 429 — backoff {}s (attempt {})", wait, attempt + 1)
                    await asyncio.sleep(wait)
                    continue
                r.raise_for_status()
                return r.json()
            except (httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                if attempt == _MAX_RETRIES - 1:
                    raise
                logger.warning(
                    "kimdis opendata {}/{} attempt {} failed: {}",
                    kind, page, attempt + 1, exc,
                )
                await asyncio.sleep(3 + attempt * 4)
    raise RuntimeError("unreachable")


def _date_window(
    date_from: date, date_to: date
) -> tuple[str, str]:
    delta = (date_to - date_from).days
    if delta > _MAX_WINDOW_DAYS:
        date_to = date_from + timedelta(days=_MAX_WINDOW_DAYS)
        logger.warning(
            "kimdis opendata: window capped to 180 days: {}..{}",
            date_from, date_to,
        )
    return date_from.isoformat(), date_to.isoformat()


async def fetch_window(
    kind: str,
    date_from: date,
    date_to: date,
    *,
    contract_type: str | None = None,
    max_pages: int = 400,
    timeout: float | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield every record of `kind` inside the date window (paged).

    Resumable-friendly: callers persist progress externally.
    """
    df, dt = _date_window(date_from, date_to)
    body: dict[str, Any] = {"dateFrom": df, "dateTo": dt}
    if contract_type:
        body["contractType"] = contract_type
    page = 0
    while page < max_pages:
        data = await search_kind(kind, body, page=page, timeout=timeout)
        content = data.get("content") or []
        for item in content:
            yield item
        total_pages = int(data.get("totalPages") or 0)
        if page >= total_pages - 1:
            break
        page += 1


# ── Normalization ────────────────────────────────────────────────────────────

_DURATION_UNITS = {
    "1": "days",
    "2": "months",
    "3": "years",
    "4": "weeks",
    "Ημέρες": "days",
    "Μήνες": "months",
    "Έτη": "years",
    "Εβδομάδες": "weeks",
}


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _unit_name(unit: dict[str, Any] | None) -> str | None:
    if not unit:
        return None
    value = unit.get("value") or ""
    return value.strip() or None


def _duration_unit(raw: dict[str, Any] | None) -> str:
    key = str((raw or {}).get("key", ""))
    if key in _DURATION_UNITS:
        return _DURATION_UNITS[key]
    value = (raw or {}).get("value", "")
    return _DURATION_UNITS.get(str(value), "days")


def compute_expiry(
    *,
    end_date: str | None,
    no_end_date: bool | None,
    start_date: str | None,
    duration: float | None,
    duration_unit: dict[str, Any] | None,
) -> datetime | None:
    """Ημερομηνία λήξης — δομημένη ή υπολογισμένη από έναρξη+διάρκεια."""
    end = _parse_date(end_date)
    if end:
        return end
    if no_end_date:
        return None
    start = _parse_date(start_date)
    if not start or not duration or duration <= 0:
        return None
    unit = _duration_unit(duration_unit)
    if unit == "days":
        return start + timedelta(days=int(duration))
    if unit == "weeks":
        return start + timedelta(weeks=int(duration))
    if unit == "months":
        month = start.month - 1 + int(duration)
        year = start.year + month // 12
        month = month % 12 + 1
        day = min(start.day, 28)
        return start.replace(year=year, month=month, day=day)
    if unit == "years":
        try:
            return start.replace(year=start.year + int(duration))
        except ValueError:  # 29 Φεβρ
            return start.replace(year=start.year + int(duration), day=28)
    return None


def compute_duration_days(
    *,
    start_date: str | None,
    end_date: str | None,
    no_end_date: bool | None,
    duration: float | None,
    duration_unit: dict[str, Any] | None,
    computed_expiry: datetime | None,
) -> int | None:
    """Διάρκεια σύμβασης σε ημέρες (end−start, ή duration×unit).

    Κρίσιμο για το ραντάρ: οι εφάπαξ απευθείας αναθέσεις (συναυλίες κλπ)
    έχουν διάρκεια σχεδόν μηδέν — τις φιλτράρουμε με ≥90 ημέρες.
    """
    start = _parse_date(start_date)
    end = _parse_date(end_date) or computed_expiry
    if start and end and not no_end_date:
        return max(0, (end - start).days)
    if start and duration and duration > 0:
        unit = _duration_unit(duration_unit)
        if unit == "days":
            return int(duration)
        if unit == "weeks":
            return int(duration) * 7
        if unit == "months":
            return int(duration) * 30
        if unit == "years":
            return int(duration) * 365
    return None


def _kv(raw: dict[str, Any] | None) -> tuple[str | None, str | None]:
    if not raw:
        return None, None
    return raw.get("key"), raw.get("value")


def _members(raw: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Συμβαλλόμενα μέρη (ανάδοχοι) με ΑΦΜ — από contractingDataDetails."""
    if not raw:
        return []
    out: list[dict[str, Any]] = []
    for m in raw.get("contractingMembersDataList") or []:
        vat = str(m.get("vatNumber") or "").strip()
        name = str(m.get("name") or "").strip()
        if not name and not vat:
            continue
        out.append({
            "vat_number": vat or None,
            "name": name or None,
            "nuts_code": (m.get("nutsCode") or {}).get("key") if isinstance(m.get("nutsCode"), dict) else None,
        })
    return out


def normalize_contract(raw: dict[str, Any]) -> dict[str, Any]:
    expiry = compute_expiry(
        end_date=raw.get("endDate"),
        no_end_date=raw.get("noEndDate"),
        start_date=raw.get("startDate"),
        duration=raw.get("contractDuration"),
        duration_unit=raw.get("contractDurationUnitOfMeasure"),
    )
    duration_days = compute_duration_days(
        start_date=raw.get("startDate"),
        end_date=raw.get("endDate"),
        no_end_date=raw.get("noEndDate"),
        duration=raw.get("contractDuration"),
        duration_unit=raw.get("contractDurationUnitOfMeasure"),
        computed_expiry=expiry,
    )
    org_key, org_value = _kv(raw.get("organization"))
    objects = []
    for o in raw.get("objectDetailsList") or []:
        quantity = o.get("quantity")
        cost = o.get("costWithoutVAT")
        unit_price = None
        if quantity and cost is not None:
            try:
                unit_price = round(float(cost) / float(quantity), 4)
            except (TypeError, ValueError, ZeroDivisionError):
                unit_price = None
        objects.append({
            "quantity": quantity,
            "unit": _unit_name(o.get("type")),
            "cost_without_vat": cost,
            "vat": o.get("vat"),
            "short_description": (o.get("shortDescription") or "").strip(),
            "cpvs": [c.get("key") for c in (o.get("cpvs") or []) if c.get("key")],
            "unit_price_eur": unit_price,
        })
    doc = {
        "adam": raw.get("referenceNumber"),
        "title": (raw.get("title") or "").strip(),
        "contract_signed_date": _parse_date(raw.get("contractSignedDate")),
        "start_date": _parse_date(raw.get("startDate")),
        "end_date": _parse_date(raw.get("endDate")),
        "no_end_date": bool(raw.get("noEndDate")),
        "computed_expiry": expiry,
        "duration_days": duration_days,
        "duration": raw.get("contractDuration"),
        "duration_unit": _duration_unit(raw.get("contractDurationUnitOfMeasure")),
        "contractors": _members(raw.get("contractingDataDetails")),
        "organization_key": org_key,
        "organization_name": org_value,
        "organization_vat": str(raw.get("organizationVatNumber") or "").strip() or None,
        "nuts_code": (raw.get("nutsCode") or {}).get("key") if isinstance(raw.get("nutsCode"), dict) else None,
        "total_cost_with_vat": raw.get("totalCostWithVAT"),
        "total_cost_without_vat": raw.get("totalCostWithoutVAT"),
        "contract_budget": raw.get("contractBudget"),
        "budget": raw.get("budget"),
        "contract_number": raw.get("contractNumber"),
        "contract_type": _kv(raw.get("contractType")),
        "procedure_type": _kv(raw.get("procedureType")),
        "award_procedure": _kv(raw.get("awardProcedure")),
        "assign_criteria": _kv(raw.get("assignCriteria")),
        "objects": objects,
        "refs": {
            "auction_adam": raw.get("auctionRefNo"),
            "request_adam": raw.get("requestRefNo"),
            "notice_adam": raw.get("noticeReferenceNumber"),
            "payment_adams": raw.get("paymentRefNo") or [],
            "diavgeia_ada": raw.get("diavgeiaADA"),
            "decision_ada": raw.get("decisionRelatedAda"),
            "next_adam": raw.get("nextRefNo"),
            "next_modified": raw.get("nextModified"),
            "next_extended": raw.get("nextExtended"),
        },
        "cancelled": bool(raw.get("cancelled")),
        "cancellation_date": _parse_date(raw.get("cancellationDate")),
        "submission_date": _parse_date(raw.get("submissionDate")),
        "last_update_date": _parse_date(raw.get("lastUpdateDate")),
        "fetched_at": datetime.now(timezone.utc),
    }
    # Data-quality: διεφθαρμένη αξία πηγής (π.χ. placeholder 111.111.111.111
    # στο ΚΗΜΔΗΣ) — σηματοδοτείται, ΠΟΤΕ δεν διορθώνεται σιωπηλά.
    from backend.core.market_graph.quality import assess_amount

    q = assess_amount(doc.get("total_cost_without_vat"),
                      doc.get("contract_budget"))
    if q["suspect"]:
        doc["value_suspect"] = True
        doc["value_note"] = q["note"]
    return doc


def normalize_payment(raw: dict[str, Any]) -> dict[str, Any]:
    org_key, org_value = _kv(raw.get("organization"))
    return {
        "adam": raw.get("referenceNumber"),
        "title": (raw.get("title") or "").strip(),
        "signed_date": _parse_date(raw.get("signedDate")),
        "submission_date": _parse_date(raw.get("submissionDate")),
        "organization_key": org_key,
        "organization_name": org_value,
        "organization_vat": str(raw.get("organizationVatNumber") or "").strip() or None,
        "total_cost_with_vat": raw.get("totalCostWithVAT"),
        "total_cost_without_vat": raw.get("totalCostWithoutVAT"),
        "contract_value": raw.get("contractValue"),
        "credit": bool(raw.get("credit")),
        "payment_commitment_code": raw.get("paymentCommitmentCode"),
        "payment_related_ada": raw.get("paymentRelatedAda"),
        "contract_adam": raw.get("contractRefNo"),
        "auction_adam": raw.get("auctionRefNo"),
        "request_adam": raw.get("requestRefNo"),
        "cancelled": bool(raw.get("cancelled")),
        "cancellation_date": _parse_date(raw.get("cancellationDate")),
        "fetched_at": datetime.now(timezone.utc),
    }


def normalize_auction(raw: dict[str, Any]) -> dict[str, Any]:
    org_key, org_value = _kv(raw.get("organization"))
    objects = []
    for o in raw.get("objectDetailsList") or []:
        quantity = o.get("quantity")
        cost = o.get("costWithoutVAT")
        unit_price = None
        if quantity and cost is not None:
            try:
                unit_price = round(float(cost) / float(quantity), 4)
            except (TypeError, ValueError, ZeroDivisionError):
                unit_price = None
        objects.append({
            "quantity": quantity,
            "unit": _unit_name(o.get("type")),
            "cost_without_vat": cost,
            "short_description": (o.get("shortDescription") or "").strip(),
            "cpvs": [c.get("key") for c in (o.get("cpvs") or []) if c.get("key")],
            "unit_price_eur": unit_price,
        })
    return {
        "adam": raw.get("referenceNumber"),
        "title": (raw.get("title") or "").strip(),
        "signed_date": _parse_date(raw.get("signedDate")),
        "submission_date": _parse_date(raw.get("submissionDate")),
        "contractors": _members(raw.get("contractingDataDetails")),
        "organization_key": org_key,
        "organization_name": org_value,
        "organization_vat": str(raw.get("organizationVatNumber") or "").strip() or None,
        "total_cost_with_vat": raw.get("totalCostWithVAT"),
        "total_cost_without_vat": raw.get("totalCostWithoutVAT"),
        "auction_amount": raw.get("auctionAmount"),
        "budget": raw.get("budget"),
        "contract_type": _kv(raw.get("contractType")),
        "procedure_type": _kv(raw.get("procedureType")),
        "award_procedure": _kv(raw.get("awardProcedure")),
        "contract_duration": raw.get("contractDuration"),
        "contract_duration_unit": _duration_unit(raw.get("contractDurationUnitOfMeasure")),
        "objects": objects,
        "refs": {
            "contract_adam": raw.get("contractRefNo"),
            "notice_adam": raw.get("noticeRefNo"),
            "request_adams": raw.get("approvedRequestsList") or [],
            "payment_adams": raw.get("paymentRefNo") or [],
        },
        "cancelled": bool(raw.get("cancelled")),
        "cancellation_date": _parse_date(raw.get("cancellationDate")),
        "fetched_at": datetime.now(timezone.utc),
    }


async def fetch_kind_window(
    kind: str,
    date_from: date,
    date_to: date,
    *,
    contract_type: str | None = None,
    max_pages: int = 400,
    timeout: float | None = None,
) -> list[dict[str, Any]]:
    """Collect a full window into a list (with per-page logging)."""
    out: list[dict[str, Any]] = []
    async for item in fetch_window(
        kind, date_from, date_to,
        contract_type=contract_type, max_pages=max_pages, timeout=timeout,
    ):
        out.append(item)
    if out:
        logger.info(
            "kimdis opendata: window {}..{} fetched {} {} record(s)",
            date_from, date_to, len(out), kind,
        )
    return out


# ── Notices (ενεργές προκηρύξεις — Η ΚΑΛΥΨΗ ΕΣΗΔΗΣ) ─────────────────────────

def normalize_notice(raw: dict[str, Any]) -> dict[str, Any]:
    """Πρόσκληση/Προκήρυξη/Διακήρυξη (ΑΔΑΜ ##PROC#########) → kimdis_notices doc.

    ΑΥΤΟ ΕΙΝΑΙ ΤΟ ΕΣΗΔΗΣ: κάθε δημόσια διακήρυξη καταχωρείται στο ΚΗΜΔΗΣ με
    - finalSubmissionDate (καταληκτική υποβολής προσφορών = deadline)
    - digitalPlatform ("ΕΣΗΔΗΣ Π&Υ" / "ΕΣΗΔΗΣ ΔΕ" / "Μη ηλεκτρονική διαδικασία")
    - systemicNumbers[] (αριθμός ηλεκτρονικού διαγωνισμού)
    - biddingWebsite (σύνδεσμος υποβολής)
    - objectDetails[].cpvs με ελληνικές περιγραφές, budget, φορέα, διαδικασία
    - amendPreviousNotice/amendedNoticeADAM (τροποποιήσεις — δεν μετράνε σαν νέες)
    """
    org_key, org_value = _kv(raw.get("organization"))
    platform_key, platform_value = _kv(raw.get("digitalPlatform"))
    conducting_key, conducting_value = _kv(raw.get("conductingProceedings"))
    objects = []
    for o in raw.get("objectDetails") or []:
        cpvs = [(c.get("key") or "") for c in (o.get("cpvs") or []) if c.get("key")]
        objects.append({
            "quantity": o.get("quantity"),
            "unit": _unit_name(o.get("type")),
            "cost_without_vat": o.get("costWithoutVAT"),
            "vat": o.get("vat"),
            "short_description": (o.get("shortDescription") or "").strip(),
            "cpvs": cpvs,
            "cpv_descriptions": {
                c.get("key"): c.get("value") for c in (o.get("cpvs") or []) if c.get("key")
            },
            "good_services": _kv(o.get("goodServices")),
            "green_contracts": _kv(o.get("greenContracts")),
        })
    return {
        "adam": raw.get("referenceNumber"),
        "title": (raw.get("title") or "").strip(),
        "final_submission_date": _parse_date(raw.get("finalSubmissionDate")),
        "published_date": _parse_date(raw.get("publishedDate")),
        "signed_date": _parse_date(raw.get("signedDate")),
        "submission_date": _parse_date(raw.get("submissionDate")),
        "last_update_date": _parse_date(raw.get("lastUpdateDate")),
        "cancelled": bool(raw.get("cancelled")),
        "cancellation_date": _parse_date(raw.get("cancellationDate")),
        "cancellation_reason": raw.get("cancellationReason"),
        "cancellation_ada": raw.get("cancellationADA"),
        "is_amendment": bool(raw.get("amendPreviousNotice")),
        "amended_notice_adam": raw.get("amendedNoticeADAM"),
        "framework_agreement_notice_adam": raw.get("frameworkAgreementNoticeADAM"),
        "related_notice_adam": raw.get("relatedNoticeADAM"),
        "amends_notice_adams": raw.get("amendsNoticeRefNo") or [],
        "auction_adams": raw.get("auctionRefNo") or [],
        "organization_key": org_key,
        "organization_name": org_value,
        "organization_vat": str(raw.get("organizationVatNumber") or "").strip() or None,
        "nuts_code": (raw.get("nutsCode") or {}).get("key") if isinstance(raw.get("nutsCode"), dict) else None,
        "budget": raw.get("budget"),
        "total_cost_with_vat": raw.get("totalCostWithVAT"),
        "total_cost_without_vat": raw.get("totalCostWithoutVAT"),
        "contract_type": _kv(raw.get("contractType")),
        "type_of_procedure": _kv(raw.get("typeOfProcedure")),
        "award_procedure": _kv(raw.get("awardProcedure")),
        "criteria_code": _kv(raw.get("criteriaCode")),
        "legal_context": _kv(raw.get("legalContext")),
        "notice_type": _kv(raw.get("noticeType")),
        "conducting_proceedings": {"key": conducting_key, "value": conducting_value},
        "digital_platform": {"key": platform_key, "value": platform_value},
        "bidding_website": raw.get("biddingWebsite"),
        "systemic_numbers": [
            str(s.get("systemicNumber")) for s in (raw.get("systemicNumbers") or [])
            if s.get("systemicNumber")
        ],
        "contract_duration": raw.get("contractDuration"),
        "contract_duration_unit": _duration_unit(raw.get("contractDurationUnitOfMeasure")),
        "offers_valid_time": raw.get("offersValidTime"),
        "offers_valid_time_unit": _duration_unit(raw.get("offersValidTimeUnitOfMeasure")),
        "option_right": _kv(raw.get("optionRight")),
        "option_right_description": raw.get("optionRightDescription"),
        "number_of_sections": raw.get("numberOfSections"),
        "objects": objects,
        "funding_details": raw.get("fundingDetails"),
        "fetched_at": datetime.now(timezone.utc),
    }


async def fetch_active_notices(
    *,
    final_date_from: date,
    final_date_to: date,
    max_pages: int = 400,
) -> list[dict[str, Any]]:
    """Όλες οι ενεργές προκηρύξεις με καταληκτική υποβολής εντός παραθύρου.

    Χρησιμοποιεί το finalDateFrom/finalDateTo φίλτρο του API (deadline),
    ΟΧΙ την ημερομηνία καταχώρησης — έτσι παίρνουμε κάθε ανοιχτό διαγωνισμό.
    """
    out: list[dict[str, Any]] = []
    body: dict[str, Any] = {
        # Το API ΑΠΑΙΤΕΙ "yyyy-MM-dd HH:mm" για τα finalDate φίλτρα.
        "finalDateFrom": final_date_from.strftime("%Y-%m-%d 00:00"),
        "finalDateTo": final_date_to.strftime("%Y-%m-%d 23:59"),
    }
    page = 0
    while page < max_pages:
        data = await search_kind("notice", body, page=page)
        content = data.get("content") or []
        out.extend(content)
        total_pages = int(data.get("totalPages") or 0)
        if page >= total_pages - 1:
            break
        page += 1
    if out:
        logger.info(
            "kimdis opendata: active notices {}..{} fetched {}",
            final_date_from, final_date_to, len(out),
        )
    return out


async def close() -> None:
    pass  # clients are per-call; nothing global to close
