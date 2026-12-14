"""Resolve missing participant VATs by exact normalized name against market graph."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from backend.db.mongo import get_db


def _key(text):
    text = str(text or "").casefold()
    for ch in ".,()[]{}?/\\-_&":
        text = text.replace(ch, " ")
    return " ".join(text.split())


async def main():
    db = get_db()
    index = {}
    async for company in db["market_companies"].find(
            {}, {"vat": 1, "name": 1, "name_key": 1, "aliases": 1}):
        vat = str(company.get("vat") or "").strip()
        if not vat:
            continue
        for value in [company.get("name"), company.get("name_key"),
                      *(company.get("aliases") or [])]:
            key = _key(value)
            if key:
                index.setdefault(key, vat)
    total = 0
    resolved = 0
    async for p in db["tender_participants"].find(
            {"$or": [{"vat": None}, {"vat": ""}]},
            {"name": 1, "name_key": 1}):
        total += 1
        key = _key(p.get("name") or p.get("name_key"))
        vat = index.get(key)
        if not vat:
            vat = index.get(_key(p.get("name_key")))
        if not vat:
            continue
        await db["tender_participants"].update_one(
            {"_id": p["_id"]},
            {"$set": {"vat": vat, "vat_source": "market_alias_exact",
                      "vat_resolved_at": datetime.now(timezone.utc)}})
        resolved += 1
    print(json.dumps({"missing_before": total, "resolved": resolved},
                     ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
