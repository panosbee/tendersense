"""Build internal shadow P(win) predictions from actual participant groups."""
from __future__ import annotations

import asyncio
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone

from backend.core.graph.schema import authority_node, company_node
from backend.core.graph.model import load_active_model, predict_many
from backend.db.mongo import get_db
from evaluate_actual_participants_features import _features, _maps


def _key(value):
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


async def main():
    db = get_db()
    active = await load_active_model(db)
    if not active:
        raise SystemExit("no active model")
    docs = [d async for d in db["tender_participants"].find({})]
    groups = defaultdict(list)
    for d in docs:
        groups[d.get("source_id")].append(d)
    maps = {}
    written = 0
    report = {"groups": 0, "candidates": 0, "top1": 0.0, "top3": 0.0}
    for g in groups.values():
        wins = [x for x in g if x.get("status") == "winner" and x.get("vat")]
        non = [x for x in g if x.get("status") != "winner" and x.get("vat")]
        authority = str(g[0].get("authority") or "")
        event_at = g[0].get("event_at")
        if not wins or not non or not authority or authority.isdigit() or not event_at:
            continue
        wv = {str(x.get("vat")).strip() for x in wins}
        nv = {str(x.get("vat")).strip() for x in non}
        if wv & nv:
            continue
        year = getattr(event_at, "year", int(str(event_at)[:4]))
        if year not in maps:
            maps[year] = await _maps(db, year)
        dst = authority_node(authority)
        candidates = []
        for row in g:
            vat = str(row.get("vat") or "").strip()
            src = company_node(vat) if vat else None
            if not src:
                continue
            candidates.append({
                "vat": vat, "name": row.get("name"),
                "actual": row.get("status"),
                "score": predict_many(active["bundle"], [_features(maps[year], src, dst, g[0].get("cpv2"), year)])[0],
            })
        if len(candidates) < 2 or not any(x["actual"] == "winner" for x in candidates):
            continue
        candidates.sort(key=lambda x: -x["score"])
        report["groups"] += 1
        report["candidates"] += len(candidates)
        report["top1"] += 1.0 if candidates[0]["actual"] == "winner" else 0.0
        report["top3"] += 1.0 if any(x["actual"] == "winner" for x in candidates[:3]) else 0.0
        for rank, candidate in enumerate(candidates, 1):
            key = _key(f"{active.get('version')}|{g[0].get('source_id')}|{candidate['vat']}")
            await db["win_shadow_predictions"].update_one(
                {"_id": key},
                {"$set": {
                    "source_id": g[0].get("source_id"),
                    "authority": authority, "cpv2": g[0].get("cpv2"),
                    "candidate_vat": candidate["vat"],
                    "candidate_name": candidate["name"],
                    "score": round(float(candidate["score"]), 6),
                    "rank": rank, "actual_status": candidate["actual"],
                    "model_version": active.get("version"), "shadow": True,
                    "created_at": datetime.now(timezone.utc),
                }},
                upsert=True)
            written += 1
    if report["groups"]:
        report["top1"] /= report["groups"]
        report["top3"] /= report["groups"]
    report["written"] = written
    report["note"] = "Internal shadow ledger; never customer-facing."
    print(json.dumps(report, ensure_ascii=False, indent=2))
    await db["graph_label_runs"].insert_one({
        "kind": "win_shadow_build", **report,
        "model_version": active.get("version"),
        "created_at": datetime.now(timezone.utc),
    })


if __name__ == "__main__":
    asyncio.run(main())
