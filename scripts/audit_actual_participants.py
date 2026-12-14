"""Readiness audit for actual participant/loser candidate evaluation."""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone

from backend.db.mongo import get_db


async def main():
    db = get_db()
    docs = [d async for d in db["tender_participants"].find({})]
    groups = defaultdict(list)
    for d in docs:
        groups[d.get("source_id")].append(d)
    multi = {k: v for k, v in groups.items() if len(v) >= 2}
    winners = {k: v for k, v in multi.items()
               if any(x.get("status") == "winner" for x in v)}
    with_vat = {k: v for k, v in winners.items()
                if sum(1 for x in v if x.get("vat")) >= 2}
    clean = []
    for v in groups.values():
        wins = [x for x in v if x.get("status") == "winner" and x.get("vat")]
        non = [x for x in v if x.get("status") != "winner" and x.get("vat")]
        authority = str(v[0].get("authority") or "")
        if wins and non and authority and not authority.isdigit():
            clean.append(v)
    out = {
        "kind": "actual_participant_readiness",
        "rows": len(docs),
        "groups": len(groups),
        "multi_groups": len(multi),
        "multi_with_winner": len(winners),
        "multi_with_2vat": len(with_vat),
        "clean_groups": len(clean),
        "with_vat_rows": sum(1 for d in docs if d.get("vat")),
        "ready_for_actual_eval": len(clean) >= 50,
        "note": ("Actual candidate evaluation needs at least 50 clean groups "
                 "with named authority, winner VAT and non-winner VAT; "
                 "otherwise the result is not statistically useful."),
        "created_at": datetime.now(timezone.utc),
    }
    print(json.dumps({k: out[k] for k in out if k != "created_at"},
                     ensure_ascii=False))
    await db["graph_label_runs"].insert_one(out)


if __name__ == "__main__":
    asyncio.run(main())
