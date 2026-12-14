"""Evaluate the active link model on clean actual participant groups."""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

from backend.core.graph.labels import TARGET
from backend.core.graph.model import load_active_model, predict_many
from backend.core.graph.schema import authority_node, company_node
from backend.db.mongo import get_db


def _topk(frame, k):
    out = []
    for rows in frame.values():
        ordered = sorted(rows, key=lambda x: -x["score"])[:k]
        out.append(float(max(x["y"] for x in ordered)))
    return round(float(np.mean(out)), 6) if out else 0.0


async def main():
    db = get_db()
    active = await load_active_model(db)
    if not active:
        raise SystemExit("no active graph model")
    docs = [d async for d in db["tender_participants"].find({})]
    groups = defaultdict(list)
    for d in docs:
        groups[d.get("source_id")].append(d)
    scored = defaultdict(list)
    skipped = 0
    for rows in groups.values():
        wins = [x for x in rows if x.get("status") == "winner" and x.get("vat")]
        non = [x for x in rows if x.get("status") != "winner" and x.get("vat")]
        authority = str(rows[0].get("authority") or "")
        event_at = rows[0].get("event_at")
        if not wins or not non or not authority or authority.isdigit() or not event_at:
            continue
        year = event_at.year if hasattr(event_at, "year") else int(str(event_at)[:4])
        dst = authority_node(authority)
        if not dst:
            continue
        for row in rows:
            vat = str(row.get("vat") or "").strip()
            src = company_node(vat) if vat else None
            if not src:
                continue
            label = await db["graph_labels"].find_one(
                {"target": TARGET, "as_of_year": year, "src": src, "dst": dst},
                {"features": 1})
            if not label:
                continue
            scored[rows[0].get("source_id")].append({
                "y": 1 if row.get("status") == "winner" else 0,
                "score": predict_many(active["bundle"], [label.get("features") or {}])[0],
            })
    usable = {k: v for k, v in scored.items() if len(v) >= 2 and any(x["y"] for x in v)}
    counts = {k: len(v) for k, v in usable.items()}
    out = {
        "kind": "actual_participant_eval",
        "model_version": active.get("version"),
        "groups_total": len(groups),
        "groups_usable": len(usable),
        "candidates": sum(counts.values()),
        "top1_event_accuracy": _topk(usable, 1),
        "top3_event_accuracy": _topk(usable, 3),
        "top5_event_accuracy": _topk(usable, 5),
        "skipped": skipped,
        "note": ("Active link model evaluated on actual participant groups with "
                 "matched VATs and labels; diagnostic only, no promotion."),
        "created_at": datetime.now(timezone.utc),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    await db["graph_label_runs"].insert_one(out)


if __name__ == "__main__":
    asyncio.run(main())
