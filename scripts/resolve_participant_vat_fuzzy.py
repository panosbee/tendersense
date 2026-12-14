"""High-confidence fuzzy VAT resolution for remaining participant names."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from rapidfuzz import fuzz, process

from backend.db.mongo import get_db


def _key(text):
    text = str(text or "").casefold()
    for ch in ".,()[]{}?/\\-_&":
        text = text.replace(ch, " ")
    return " ".join(text.split())


async def main():
    db = get_db()
    choices = {}
    async for c in db["market_companies"].find(
            {}, {"vat": 1, "name": 1, "name_key": 1, "aliases": 1}):
        vat = str(c.get("vat") or "").strip()
        if not vat:
            continue
        for value in [c.get("name"), c.get("name_key"), *(c.get("aliases") or [])]:
            key = _key(value)
            if key:
                choices[key] = vat
    keys = list(choices)
    resolved = 0
    async for p in db["tender_participants"].find(
            {"$or": [{"vat": None}, {"vat": ""}]},
            {"name": 1, "name_key": 1}):
        query = _key(p.get("name") or p.get("name_key"))
        if not query:
            continue
        match = process.extractOne(
            query, keys, scorer=fuzz.token_set_ratio, score_cutoff=97)
        if not match:
            continue
        key, score, _ = match
        if query.split()[:1] != key.split()[:1]:
            continue
        await db["tender_participants"].update_one(
            {"_id": p["_id"]},
            {"$set": {"vat": choices[key], "vat_source": "fuzzy_alias_97",
                      "vat_score": round(float(score), 1),
                      "vat_resolved_at": datetime.now(timezone.utc)}})
        resolved += 1
    print(json.dumps({"resolved": resolved}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
