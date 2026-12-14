"""Buyer-level trade-credit limits and utilization (v1)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

COLLECTION = "invest_trade_limits"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def buyer_key(buyer: dict[str, Any]) -> str:
    afm = str(buyer.get("afm") or "").strip()
    if len(afm) == 9:
        return f"afm:{afm}"
    company_key = str(buyer.get("company_key") or "").strip()
    if company_key:
        return f"key:{company_key}"
    return "name:" + str(
        buyer.get("matched_name") or buyer.get("name") or "").casefold()[:120]


def _public(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in doc.items() if k not in ("_id", "org_id")}
    out["id"] = str(doc.get("_id") or "")
    return out


async def set_limit(db: Any, org_id: ObjectId, portfolio_id: str,
                    *, key: str, buyer_name: str, limit_eur: float,
                    warning_pct: float = 80) -> dict[str, Any]:
    if not ObjectId.is_valid(portfolio_id):
        raise ValueError("invalid portfolio id")
    if limit_eur <= 0:
        raise ValueError("limit_eur must be > 0")
    portfolio = await db["invest_trade_portfolios"].find_one(
        {"_id": ObjectId(portfolio_id), "org_id": org_id}, {"buyers": 1})
    if portfolio is None:
        raise ValueError("portfolio not found")
    keys = {buyer_key(b) for b in (portfolio.get("buyers") or [])}
    if key not in keys:
        raise ValueError("buyer not found in portfolio")
    doc = {
        "org_id": org_id,
        "portfolio_id": ObjectId(portfolio_id),
        "buyer_key": key[:160],
        "buyer_name": buyer_name[:180],
        "limit_eur": round(float(limit_eur), 2),
        "warning_pct": max(1.0, min(100.0, float(warning_pct))),
        "updated_at": _now(),
    }
    await db[COLLECTION].update_one(
        {"org_id": org_id, "portfolio_id": ObjectId(portfolio_id),
         "buyer_key": key[:160]},
        {"$set": doc, "$setOnInsert": {"created_at": _now()}},
        upsert=True,
    )
    fresh = await db[COLLECTION].find_one(
        {"org_id": org_id, "portfolio_id": ObjectId(portfolio_id),
         "buyer_key": key[:160]})
    return _public(fresh or doc)


async def list_limits(db: Any, org_id: ObjectId,
                      portfolio_id: str) -> dict[str, dict[str, Any]]:
    if not ObjectId.is_valid(portfolio_id):
        return {}
    rows = await db[COLLECTION].find(
        {"org_id": org_id, "portfolio_id": ObjectId(portfolio_id)}).to_list(500)
    return {str(r.get("buyer_key")): _public(r) for r in rows}


def enrich_buyers(buyers: list[dict[str, Any]],
                  limits: dict[str, dict[str, Any]]) -> None:
    for buyer in buyers:
        key = buyer_key(buyer)
        buyer["buyer_key"] = key
        limit = limits.get(key)
        balance = float(buyer.get("balance_eur") or 0)
        if not limit:
            buyer["limit"] = {
                "status": "no_limit", "limit_eur": None,
                "utilization_pct": None, "headroom_eur": None,
            }
            continue
        cap = float(limit.get("limit_eur") or 0)
        util = round(100.0 * balance / cap, 1) if cap > 0 else None
        status = ("breach" if util is not None and util > 100 else
                  "warning" if util is not None
                  and util >= float(limit.get("warning_pct") or 80)
                  else "ok")
        buyer["limit"] = {
            "id": limit.get("id"),
            "status": status,
            "limit_eur": cap,
            "utilization_pct": util,
            "headroom_eur": round(cap - balance, 2),
            "warning_pct": limit.get("warning_pct"),
        }


__all__ = ["COLLECTION", "buyer_key", "enrich_buyers", "list_limits",
           "set_limit"]
