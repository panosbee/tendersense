"""Org subject discovery for findings generation."""

from __future__ import annotations

from typing import Any

from bson import ObjectId

from backend.core.market_graph.companies import normalize_vat

MAX_SUBJECTS = 50


async def subject_vats(
    db: Any, org_id: ObjectId, *, limit: int = MAX_SUBJECTS,
) -> list[str]:
    found: list[str] = []

    def add(raw: Any) -> None:
        vat = normalize_vat(raw)
        if len(vat) == 9 and vat.isdigit() and vat not in found:
            found.append(vat)

    portfolio = await db["invest_portfolio_items"].find(
        {"org_id": org_id}, {"vat": 1},
    ).limit(limit).to_list(limit)
    for item in portfolio:
        add(item.get("vat"))

    members = await db["org_members"].find(
        {"org_id": org_id}, {"user_id": 1},
    ).limit(limit).to_list(limit)
    user_ids = [m.get("user_id") for m in members if m.get("user_id")]
    if user_ids:
        users = await db["users"].find(
            {"_id": {"$in": user_ids}, "vat_number": {"$nin": [None, ""]}},
            {"vat_number": 1},
        ).limit(limit).to_list(limit)
        for user in users:
            add(user.get("vat_number"))

    return found[:limit]
