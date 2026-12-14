"""Repair malformed 10-digit Greek VATs that map uniquely to a 9-digit VAT."""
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
    async for c in db["market_companies"].find({}, {"vat": 1, "name": 1, "name_key": 1, "aliases": 1}):
        vat = str(c.get("vat") or "").strip()
        if not vat:
            continue
        for value in [c.get("name"), c.get("name_key"), *(c.get("aliases") or [])]:
            key = _key(value)
            if key:
                index.setdefault(key, vat)
    fixed = 0
    async for p in db["tender_participants"].find(
            {"vat": {"$nin": [None, ""]}}, {"vat": 1, "name": 1, "name_key": 1}):
        raw = str(p.get("vat") or "").strip()
        digits = "".join(ch for ch in raw if ch.isdigit())
        if len(digits) != 9 or not await db["market_companies"].find_one({"vat": digits}, {"_id": 1}):
            by_name = index.get(_key(p.get("name") or p.get("name_key")))
            if by_name and by_name != raw:
                await db["tender_participants"].update_one(
                    {"_id": p["_id"]},
                    {"$set": {"vat": by_name, "vat_source": "name_for_malformed",
                              "vat_raw": raw,
                              "vat_resolved_at": datetime.now(timezone.utc)}})
                fixed += 1
            continue
        if len(digits) <= 9 or not digits.startswith("0"):
            continue
        candidates = {digits[:9], digits[-9:]}
        for candidate in candidates:
            if candidate == digits:
                continue
            if await db["market_companies"].find_one({"vat": candidate}, {"_id": 1}):
                await db["tender_participants"].update_one(
                    {"_id": p["_id"]},
                    {"$set": {"vat": candidate, "vat_source": "format_repair",
                              "vat_raw": raw,
                              "vat_resolved_at": datetime.now(timezone.utc)}})
                fixed += 1
                break
    print(json.dumps({"fixed": fixed}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
