"""EU Funding & Tenders Portal — SEDIA search adapter v2 (F8a.1).

Η ΣΩΣΤΗ συνταγή (βλ. docs/FUNDSENSE_SEDIA_RESEARCH.md):
- multipart/form-data με part `query` + per-part Content-Type: application/json
  (με σκέτο JSON body τα filters ΑΓΝΟΟΥΝΤΑΙ σιωπηλά)
- text=*** (match-all — δεν επιτρέπεται κενό)
- type=1 grant topics· status 31094502=Open, 31094501=Forthcoming
- sort=deadlineDate:ASC → τα legacy ληγμένα πρώτα· binary search για την πρώτη
  ΖΩΝΤΑΝΗ σελίδα, μετά σειριακή ανάγνωση (soonest-first) μέχρι horizon/όριο
- range ΑΓΝΟΕΙΤΑΙ → client-side φίλτρο deadline
- metadata values = single-element arrays· deadline `+0000` format· dedup
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import unquote

import httpx

from backend.core.fundsense.sources.base import extract_numbers, first

SOURCE = "eu_ft"
_SEARCH_URL = "https://api.tech.ec.europa.eu/search-api/prod/rest/search"

_DOC_URL_RX = re.compile(
    r"https?://[^\"'\\\s<>]+\.(?:pdf|docx?|xlsx?|xlsm)[^\"'\\\s<>]*",
    re.I)
_DOC_ORDER = {"work_programme": 0, "programme_guide": 1, "document": 2,
              "annexes": 3, "guidance": 4, "form": 5}


def _doc_kind(url: str, name: str) -> str:
    low_url = url.casefold()
    low_name = name.casefold()
    if "/wp-call/" in low_url or low_name.startswith("wp-"):
        return "work_programme"
    if "programme-guide" in low_url:
        return "programme_guide"
    if "annex" in low_name or "general-annex" in low_url:
        return "annexes"
    if "/temp-form/" in low_url or low_name.startswith(("af_", "ef_")):
        return "form"
    if "/guidance/" in low_url or "/agr-contr/" in low_url:
        return "guidance"
    return "document"


def extract_document_urls(metadata: dict[str, Any]) -> list[dict[str, str]]:
    """Επίσημα έγγραφα (PDF/XLSX/...) από topicConditions + supportInfo.

    Καθαρή συνάρτηση (testable): dedupe ανά URL, ταξινόμηση με προτεραιότητα
    στο Work Programme (περιέχει τις συνθήκες του topic).
    """
    found: dict[str, str] = {}
    for key in ("topicConditions", "supportInfo"):
        text = json.dumps(metadata.get(key), ensure_ascii=False)
        for match in _DOC_URL_RX.findall(text):
            found.setdefault(match, key)
    docs: list[dict[str, str]] = []
    for url, source_key in found.items():
        name = unquote(url.rstrip("/").rsplit("/", 1)[-1])[:140]
        docs.append({"url": url, "name": name,
                     "kind": _doc_kind(url, name), "source_field": source_key})
    docs.sort(key=lambda item: (_DOC_ORDER.get(item["kind"], 9),
                                item["name"]))
    return docs

_OPEN = "31094502"
_FORTHCOMING = "31094501"
_STATUS_WORDS = {
    "open": "open", "forthcoming": "forecast", "closed": "closed",
    "ended": "closed", "suspended": "closed",
}
_STATUS_CODES = {
    "31094502": "open", "31094501": "forecast",
    "31094503": "closed", "310945031": "closed", "99999998": "closed",
}
_HORIZON_DAYS = 550
_MAX_SCAN_PAGES = 100
_TZ_RX = re.compile(r"([+-]\d{2})(\d{2})$")


def parse_sedia_datetime(value: Any) -> datetime | None:
    """`2026-10-08T00:00:00.000+0000` → aware datetime."""
    if not value:
        return None
    text = str(value).strip()
    text = _TZ_RX.sub(r"\1:\2", text)
    text = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def status_to_call_status(value: Any) -> str:
    raw = str(value or "").strip()
    if raw in _STATUS_CODES:
        return _STATUS_CODES[raw]
    return _STATUS_WORDS.get(raw.lower(), "unknown")


def budget_from_overview(raw: Any) -> float | None:
    """budgetOverview = JSON string· κρατάμε το μέγιστο ποσό (indicative)."""
    if not raw:
        return None
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return None
    numbers = extract_numbers(data)
    return max(numbers) if numbers else None


def _row_deadline(row: dict[str, Any]) -> datetime | None:
    md = row.get("metadata") or {}
    return parse_sedia_datetime(first(md.get("deadlineDate")))


def _row_is_live(row: dict[str, Any], now: datetime) -> bool:
    d = _row_deadline(row)
    return bool(d and now < d <= now + timedelta(days=_HORIZON_DAYS))


def _dsl(status_code: str) -> dict[str, Any]:
    return {"bool": {"must": [
        {"terms": {"type": ["1"]}},
        {"terms": {"status": [status_code]}},
        {"terms": {"language": ["en"]}},  # ΕΠΙΒΕΒΑΙΩΜΕΝΟ: 6267→369, en-only
    ]}}


def readable_program(value: Any) -> str | None:
    """Το index δίνει άλλοτε ονόματα («Horizon Europe») άλλοτε numeric ids."""
    text = str(first(value) or "").strip()
    if not text or text.isdigit():
        return None
    return text[:200]


async def _search(
    client: httpx.AsyncClient, *, status_code: str, page: int, page_size: int,
) -> dict[str, Any]:
    url = (
        f"{_SEARCH_URL}?apiKey=SEDIA&text=***&pageSize={page_size}"
        f"&pageNumber={page}&sort=deadlineDate:ASC"
    )
    resp = await client.post(url, files={
        "query": (None, json.dumps(_dsl(status_code)), "application/json"),
    })
    resp.raise_for_status()
    return resp.json()


async def _pages_for_status(
    client: httpx.AsyncClient, *, status_code: str, page_size: int,
    scan_pages: int, now: datetime,
) -> list[dict[str, Any]]:
    """Σκανάρει τις πρώτες σελίδες και κρατά ΜΟΝΟ ζωντανά rows.

    Γιατί όχι binary search: το `sort=deadlineDate:ASC` ΔΕΝ είναι αξιόπιστο
    (σελίδες μεικτές — το είδαμε live) και τα legacy ληγμένα βρίσκονται
    διάσπαρτα. Το scan + client-side φίλτρο είναι ντετερμινιστικό.
    """
    meta = await _search(client, status_code=status_code, page=1,
                         page_size=page_size)
    total = int(meta.get("totalResults") or 0)
    pages_total = max(1, min(_MAX_SCAN_PAGES,
                             (total + page_size - 1) // page_size))
    out: list[dict[str, Any]] = []
    for page in range(1, min(pages_total, scan_pages) + 1):
        meta = await _search(client, status_code=status_code, page=page,
                             page_size=page_size)
        rows = meta.get("results") or []
        out.extend(r for r in rows if _row_is_live(r, now))
    return out


async def fetch(
    *, page_size: int = 100, max_pages: int = 6,
) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    collected: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        for status_code in (_OPEN, _FORTHCOMING):
            collected.extend(await _pages_for_status(
                client, status_code=status_code, page_size=page_size,
                scan_pages=max_pages, now=now))

    deduped: dict[str, dict[str, Any]] = {}
    for row in collected:
        md = row.get("metadata") or {}
        ident = first(md.get("identifier")) or first(md.get("callIdentifier"))
        if ident:
            deduped[str(ident)] = row
    return list(deduped.values())


def normalize(raw: dict[str, Any]) -> dict[str, Any] | None:
    md = raw.get("metadata") or {}
    identifier = first(md.get("identifier")) or first(md.get("callIdentifier"))
    title = first(md.get("title"))
    if not identifier or not title:
        return None

    deadline = parse_sedia_datetime(first(md.get("deadlineDate")))
    status = status_to_call_status(first(md.get("status")))
    if status == "unknown" and deadline:
        now = datetime.now(timezone.utc)
        status = ("open" if deadline > now
                  else "closed")

    budgets = (extract_numbers(md.get("esIN_overallBudget"))
               or extract_numbers(md.get("esIN_awardedBudget"))
               or [])
    budget = budget_from_overview(first(md.get("budgetOverview")))
    if budget is None and budgets:
        budget = max(budgets)

    program = (readable_program(first(md.get("esST_programmes")))
               or readable_program(first(md.get("programmeDivision")))
               or readable_program(first(md.get("esST_subProgramme"))))

    return {
        "source": SOURCE,
        "source_id": str(identifier),
        "source_url": (
            "https://ec.europa.eu/info/funding-tenders/opportunities/portal/"
            f"screen/opportunities/topic-details/{identifier}"),
        "title": str(title)[:300],
        "summary": None,
        "instrument_family": "grant",
        "program": program,
        "topic": str(identifier),
        "region": "ΕΕ",
        "country_scope": [],
        "deadline": deadline,
        "opens_at": None,
        "budget_eur": budget,
        "funding_rate": None,
        "call_status": status,
        "eligibility_rules": [],
        "evidence_required": [],
        "raw": {
            "identifier": identifier,
            "callIdentifier": first(md.get("callIdentifier")),
            "status": first(md.get("status")),
            "frameworkProgramme": first(md.get("frameworkProgramme")),
            "typesOfAction": first(md.get("typesOfAction")),
            "type": "topic",
            # Document/field intelligence (Call Brief): μόνο ό,τι δίνει η πηγή.
            "callTitle": first(md.get("callTitle")),
            "specificObjective": first(md.get("specificObjective")),
            "destinationDescription": first(md.get("destinationDescription")),
            "destinationDetails": first(md.get("destinationDetails")),
            "topicConditions": first(md.get("topicConditions")),
            "keywords": first(md.get("keywords")),
            "esST_FileName": first(md.get("esST_FileName")),
            "esST_URL": first(md.get("esST_URL")),
            "esST_checksum": first(md.get("esST_checksum")),
            # Επίσημα έγγραφα (Work Programme, guide, φόρμες) — πλήρη URLs
            # από topicConditions/supportInfo. Η βάση για το deep analysis.
            "call_documents": extract_document_urls(md),
        },
    }
