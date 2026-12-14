"""Resolve numeric Diavgeia organization IDs in participant rows to labels."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx

from backend.db.mongo import get_db


async def main():
    db = get_db()
    ids = [x for x in await db["tender_participants"].distinct("authority")
           if str(x or "").isdigit()]
    resolved = 0
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        for org_id in ids:
            try:
                r = await client.get(
                    f"https://diavgeia.gov.gr/luminapi/opendata/organizations/{org_id}",
                    headers={"Accept": "application/json"})
                if r.status_code != 200:
                    continue
                label = str((r.json() or {}).get("label") or "").strip()
                if not label:
                    continue
                res = await db["tender_participants"].update_many(
                    {"authority": org_id},
                    {"$set": {"authority": label, "authority_id": org_id,
                              "authority_label_source": "diavgeia",
                              "authority_label_at": datetime.now(timezone.utc)}})
                resolved += res.modified_count
            except Exception:
                continue
    print(json.dumps({"numeric_ids": len(ids), "rows_updated": resolved},
                     ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
