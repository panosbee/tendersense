"""FinancialFilings.eu client and normalized financial statements.

The provider is used for listed companies where GEMI assembly PDFs are stale or
unavailable. Results are cached in Mongo because the structured financials
endpoint costs credits per company. No API key is stored in this module.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from loguru import logger

from backend.config import get_settings
from backend.core.market_graph.companies import normalize_vat

CACHE = "fr_financials_cache"
COMPANY_CACHE = "fr_company_cache"
CACHE_DAYS = 30
COMPANY_CACHE_DAYS = 90


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _float(value: Any) -> float | None:
    if value in (None, "", "-", "—"):
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _listed_map() -> dict[str, dict[str, Any]]:
    path = Path(__file__).resolve().parents[3] / "data" / "xaa_listed.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, dict[str, Any]] = {}
    for row in data.get("listed") or []:
        if not isinstance(row, dict):
            continue
        vat = normalize_vat(row.get("afm") or "")
        if vat:
            out[vat] = row
    return out


async def _get(path: str, params: dict[str, Any] | None = None) -> dict | None:
    settings = get_settings()
    if not settings.fr_api_key:
        return None
    url = settings.fr_base_url.rstrip("/") + path
    try:
        async with httpx.AsyncClient(timeout=settings.fr_timeout_sec) as client:
            resp = await client.get(
                url, params=params,
                headers={"X-API-Key": settings.fr_api_key,
                         "Accept": "application/json"},
            )
        if resp.status_code in (401, 403):
            logger.warning("financial reports auth failed: {}", resp.status_code)
            return None
        if resp.status_code == 429:
            logger.warning("financial reports rate limited")
            return None
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("financial reports {} failed: {}", path, exc)
        return None


async def resolve_company(db: Any, *, afm: str) -> dict[str, Any] | None:
    vat = normalize_vat(afm)
    listed = _listed_map().get(vat)
    if not listed:
        return None
    cache_key = f"isin:{listed.get('isin') or vat}"
    cached = await db[COMPANY_CACHE].find_one({"_id": cache_key})
    if cached:
        fetched = cached.get("fetched_at")
        if isinstance(fetched, datetime):
            if fetched.tzinfo is None:
                fetched = fetched.replace(tzinfo=timezone.utc)
            if _now() - fetched < timedelta(days=COMPANY_CACHE_DAYS):
                return cached.get("company")
    query = listed.get("isin") or listed.get("name") or vat
    data = await _get("/companies/", {"search": query, "page_size": 10})
    rows = (data or {}).get("results") or []
    pick = None
    isin = str(listed.get("isin") or "").upper()
    for row in rows:
        row_isins = {str(x).upper() for x in (row.get("isins") or [])}
        if isin and isin in row_isins:
            pick = row
            break
    if pick is None and len(rows) == 1:
        pick = rows[0]
    if not pick or not pick.get("id"):
        return None
    company = {
        "id": int(pick["id"]),
        "name": pick.get("name"),
        "isin": isin or ((pick.get("isins") or [None])[0]),
        "country_code": pick.get("country_code"),
        "lei": pick.get("lei"),
    }
    await db[COMPANY_CACHE].update_one(
        {"_id": cache_key},
        {"$set": {"company": company, "fetched_at": _now()}},
        upsert=True,
    )
    return company


def _line_map(statement: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for item in statement.get("line_items") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "")
        value = _float(item.get("value"))
        if code and value is not None:
            out[code] = value
    return out


def _statement_for(period: dict[str, Any], kind: str) -> dict[str, Any] | None:
    for statement in period.get("statements") or []:
        if str(statement.get("statement_type")) == kind:
            return statement
    return None


def normalize_period(period: dict[str, Any], company: dict[str, Any]) -> dict[str, Any]:
    income = _line_map(_statement_for(period, "IS") or {})
    balance = _line_map(_statement_for(period, "BS") or {})
    cash = _line_map(_statement_for(period, "CFS") or {})
    latest_filing = (_statement_for(period, "IS") or {}).get("source_filing") or {}
    year = int(period.get("fiscal_year")) if str(period.get("fiscal_year") or "").isdigit() else None
    statements = {
        "year": year,
        "scale": "EUR",
        "company_name": company.get("name"),
        "auditor": None,
        "evidence": {},
        "income": {
            "revenue": income.get("revenue"),
            "gross_profit": income.get("gross_profit"),
            "ebitda": income.get("ebitda"),
            "ebit": income.get("ebit") or income.get("operating_income_loss"),
            "net_income": (income.get("net_income_loss")
                           or income.get("net_income_to_common_including_extra_items")
                           or income.get("consolidated_net_income")),
            "interest_expense": income.get("interest_expense"),
        },
        "balance": {
            "total_assets": balance.get("total_assets"),
            "current_assets": balance.get("total_current_assets"),
            "inventory": balance.get("inventory"),
            "receivables": balance.get("total_receivables") or balance.get("accounts_receivable"),
            "cash": balance.get("cash_and_equivalents")
            or balance.get("total_cash_and_short_term_investments"),
            "equity": balance.get("total_equity"),
            "total_debt": balance.get("total_debt_bs"),
            "long_term_debt": balance.get("long_term_debt"),
            "current_liabilities": balance.get("total_current_liabilities"),
        },
        "cashflow": {
            "operating_cf": cash.get("cash_from_operations"),
            "investing_cf": cash.get("cash_from_investing"),
            "financing_cf": cash.get("cash_from_financing"),
            "capex": cash.get("capital_expenditures") or cash.get("capex"),
        },
    }
    filing_url = latest_filing.get("viewer_url") or latest_filing.get("document_url")
    return {
        "year": year,
        "period": period.get("fiscal_period"),
        "period_end": period.get("period_end_date"),
        "statements": statements,
        "source_url": filing_url,
        "source_filing_id": latest_filing.get("id"),
        "source_filing_type": latest_filing.get("filing_type"),
        "source_release_at": latest_filing.get("release_datetime"),
    }


def _best_period(periods: list[dict[str, Any]]) -> dict[str, Any] | None:
    rows = [p for p in periods if p.get("statements")]
    if not rows:
        return None
    rows.sort(key=lambda p: str(p.get("period_end_date") or ""), reverse=True)
    return rows[0]


async def fetch_for_vat(db: Any, afm: str) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.fr_api_key:
        return None
    listed = _listed_map().get(normalize_vat(afm))
    if not listed:
        return None
    company = await resolve_company(db, afm=afm)
    if not company:
        return None
    cache_key = f"company:{company['id']}"
    cached = await db[CACHE].find_one({"_id": cache_key})
    if cached:
        fetched = cached.get("fetched_at")
        if isinstance(fetched, datetime):
            if fetched.tzinfo is None:
                fetched = fetched.replace(tzinfo=timezone.utc)
            if _now() - fetched < timedelta(days=CACHE_DAYS):
                return cached.get("normalized")
    data = await _get(f"/companies/{company['id']}/financials/")
    if not data:
        return None
    period = _best_period(data.get("periods") or [])
    if not period:
        return None
    normalized = normalize_period(period, company)
    normalized.update({
        "afm": normalize_vat(afm),
        "company_name": company.get("name"),
        "source": "financialreports",
        "provider": "financialreports.eu",
        "provider_company_id": company.get("id"),
        "provider_isin": company.get("isin"),
        "as_of": normalized.get("source_release_at") or normalized.get("period_end"),
        "fetched_at": _now(),
        "disclaimer": ("FinancialFilings.eu structured filing data; vendor extraction, "
                       "not audited. Verify against the source filing before decisions."),
    })
    await db[CACHE].update_one(
        {"_id": cache_key},
        {"$set": {"normalized": normalized, "fetched_at": _now()}},
        upsert=True,
    )
    return normalized


__all__ = ["fetch_for_vat", "normalize_period", "resolve_company"]
