"""Entity Risk Monitor — companies the org/user already follows.

Sources are read-only: Portfolio (org), Group (org) and Watchlist (user).
The monitor is deliberately separate from the exposure ledger; a followed
company is not a credit exposure.
"""
from __future__ import annotations

import re
from typing import Any

MAX_ITEMS = 30


def _add(rows: dict[str, dict[str, Any]], *, name: Any, vat: Any,
         source: str) -> None:
    name = str(name or "").strip()[:180]
    vat = str(vat or "").strip()
    key = vat or "name:" + name.casefold()
    if not name and not vat:
        return
    row = rows.setdefault(key, {
        "key": key, "vat": vat or None, "name": name or vat,
        "sources": [],
    })
    if source not in row["sources"]:
        row["sources"].append(source)


async def _watchlist_companies(db: Any, user_id: Any) -> list[dict[str, Any]]:
    items = await db["watchlist_items"].find(
        {"user_id": user_id, "kind": "company", "active": True},
        {"key": 1, "label": 1}).to_list(100)
    out = []
    for item in items:
        label = str(item.get("label") or item.get("key") or "")
        key = str(item.get("key") or "")
        company = await db["market_companies"].find_one(
            {"$or": [
                {"name_key": key},
                {"name": {"$regex": "^" + re.escape(label[:60]) + "$",
                          "$options": "i"}},
            ]},
            {"vat": 1, "name": 1},
        )
        if company:
            out.append({"vat": company.get("vat"),
                        "name": company.get("name") or label})
        else:
            out.append({"vat": None, "name": label})
    return out


async def _graph_paths(db: Any, vat: Any) -> dict[str, Any]:
    vat = str(vat or "").strip()
    if len(vat) != 9 or not vat.isdigit():
        return {"ownership": [], "contracts": []}
    company = f"company:{vat}"
    ownership = []
    async for e in db["graph_edges"].find(
            {"relation": {"$in": ["SHAREHOLDER_OF", "SUBSIDIARY_OF",
                                  "CONTROLLED_BY"]},
             "$or": [{"src": company}, {"dst": company}],
             "valid_to": None},
            {"src": 1, "dst": 1, "relation": 1, "confidence": 1,
             "valid_from": 1, "source": 1}).limit(10):
        ownership.append({
            "src": e.get("src"), "dst": e.get("dst"),
            "relation": e.get("relation"),
            "confidence": e.get("confidence"),
            "valid_from": (e.get("valid_from").isoformat()
                           if hasattr(e.get("valid_from"), "isoformat")
                           else e.get("valid_from")),
            "source": e.get("source"),
        })
    contracts = []
    async for e in db["graph_edges"].find(
            {"relation": "AWARDED_CONTRACT_TO", "src": company,
             "valid_to": None},
            {"dst": 1, "valid_from": 1, "properties": 1}).sort(
                "valid_from", -1).limit(5):
        contracts.append({
            "authority": e.get("dst"),
            "date": (e.get("valid_from").isoformat()
                     if hasattr(e.get("valid_from"), "isoformat")
                     else e.get("valid_from")),
            "value_eur": (e.get("properties") or {}).get("value_eur"),
        })
    return {"ownership": ownership, "contracts": contracts}


async def overview(db: Any, org_id: Any, user_id: Any) -> dict[str, Any]:
    rows: dict[str, dict[str, Any]] = {}
    portfolio = await db["invest_portfolio_items"].find(
        {"org_id": org_id}, {"vat": 1, "name": 1}).to_list(100)
    for item in portfolio:
        _add(rows, name=item.get("name"), vat=item.get("vat"),
             source="portfolio")
    group = await db["group_entities"].find(
        {"org_id": org_id}, {"vat": 1, "name": 1}).to_list(100)
    for item in group:
        _add(rows, name=item.get("name"), vat=item.get("vat"), source="group")
    for item in await _watchlist_companies(db, user_id):
        _add(rows, name=item.get("name"), vat=item.get("vat"),
             source="watchlist")

    vats = [r["vat"] for r in rows.values() if r.get("vat")]
    market: dict[str, dict[str, Any]] = {}
    if vats:
        async for doc in db["market_companies"].find(
                {"vat": {"$in": vats}},
                {"vat": 1, "name": 1, "decayed_eur": 1, "n_contracts": 1,
                 "n_orgs": 1, "cpv2": 1, "gemi": 1}):
            market[str(doc.get("vat"))] = doc
    companies: dict[str, dict[str, Any]] = {}
    if vats:
        async for doc in db["invest_companies"].find(
                {"contractor_afm": {"$in": vats}},
                {"key": 1, "contractor_afm": 1}):
            companies[str(doc.get("contractor_afm"))] = doc

    book: dict[str, float] = {}
    async for e in db["invest_exposures"].find(
            {"org_id": org_id, "counterparty_vat": {"$in": vats},
             "$or": [{"valid_to": None}, {"valid_to": {"$exists": False}}]},
            {"counterparty_vat": 1, "amount_eur": 1,
             "mitigation_eur": 1}):
        vat = str(e.get("counterparty_vat") or "")
        amount = float(e.get("amount_eur") or 0)
        mitigation = min(amount, max(0.0, float(e.get("mitigation_eur") or 0)))
        book[vat] = round(book.get(vat, 0.0) + amount - mitigation, 2)

    items = []
    for row in rows.values():
        vat = row.get("vat")
        mc = market.get(vat) or {}
        company = companies.get(vat) or {}
        company_key = company.get("key") or (vat if len(str(vat)) == 9 else None)
        risk = None
        if company_key:
            try:
                from backend.core.investsense.risk_bayes import \
                    company_risk_probability

                risk = await company_risk_probability(db, company_key)
            except Exception:  # noqa: BLE001
                risk = None
        items.append({
            **row,
            "company_key": company_key,
            "in_graph": bool(mc),
            "name": mc.get("name") or row["name"],
            "n_contracts": int(mc.get("n_contracts") or 0),
            "public_exposure_eur": round(
                float(mc.get("decayed_eur") or 0), 2),
            "n_orgs": mc.get("n_orgs"),
            "cpv2": mc.get("cpv2"),
            "book_exposure_eur": book.get(vat, 0.0),
            "risk_direction": ({
                "level": risk.get("direction_level"),
                "label": risk.get("direction_label"),
            } if risk else None),
            "risk_probability": ({
                "probability": risk.get("probability"),
                "coverage": risk.get("coverage"),
                "horizon_days": risk.get("horizon_days"),
            } if risk else None),
            "graph_paths": await _graph_paths(db, vat),
        })
    items.sort(key=lambda x: (
        -len(x["sources"]), -float(x.get("public_exposure_eur") or 0),
        str(x.get("name") or "")))
    source_counts: dict[str, int] = {}
    for item in items:
        for source in item["sources"]:
            source_counts[source] = source_counts.get(source, 0) + 1
    return {
        "items": items[:MAX_ITEMS],
        "counts": {"entities": len(items), "sources": source_counts},
        "note": ("Entity risk monitor από Portfolio/Group/Watchlist. "
                 "Η δημόσια έκθεση είναι diagnostic· δεν είναι book exposure."),
    }


__all__ = ["overview"]
