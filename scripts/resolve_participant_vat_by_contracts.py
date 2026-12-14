"""Resolve missing/malformed participant VAT from name, preferring market history."""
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
    async for c in db["market_companies"].find(
            {}, {"vat": 1, "name": 1, "name_key": 1, "aliases": 1,
                 "n_contracts": 1}):
        vat = str(c.get("vat") or "").strip()
        if not vat:
            continue
        score = int(c.get("n_contracts") or 0)
        for value in [c.get("name"), c.get("name_key"), *(c.get("aliases") or [])]:
            key = _key(value)
            if key and (key not in index or score > index[key][1]):
                index[key] = (vat, score)
    fixed = 0
    async for p in db["tender_participants"].find({}, {"vat": 1, "name": 1, "name_key": 1}):
        raw = str(p.get("vat") or "").strip()
        digits = "".join(ch for ch in raw if ch.isdigit())
        valid = len(digits) == 9 and await db["market_companies"].find_one(
            {"vat": digits}, {"_id": 1})
        if valid:
            continue
        hit = index.get(_key(p.get("name") or p.get("name_key")))
        if not hit:
            continue
        vat, score = hit
        if not vat or vat == raw:
            continue
        await db["tender_participants"].update_one(
            {"_id": p["_id"]},
            {"$set": {"vat": vat, "vat_source": "name_contract_history",
                      "vat_score": score, "vat_raw": raw,
                      "vat_resolved_at": datetime.now(timezone.utc)}})
        fixed += 1
    print(json.dumps({"fixed": fixed}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
