"""End-to-end collector freshness audit.

Checks the live ``crawler_runs`` ledger against expected cadences and prints
collection freshness. Run on the server with the application venv:

    cd /var/www/tendersense && .venv/bin/python scripts/data_freshness_audit.py

Use ``--strict`` in a soak/cron gate; it exits 1 when a recorded source is stale.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.db.mongo import get_db

# source -> expected interval in minutes
EXPECTED = {
    "isupplies": 15,
    "diavgeia": 15,
    "kimdis": 15,
    "eshdis": 15,
    "enrich_details": 10,
    "notifications_sweep": 10,
    "agents_auto_runner": 15,
    "priority_alerts": 15,
    "admin_alerts": 30,
    "deadline_reminders": 30,
    "watchlist_sweep": 15,
    "pre_tender_index": 20,
    "market_graph_enrich": 60,
    "financials_backfill": 30,
    "participation_extract": 180,
    "scout": 150,
    "bi_compute": 1440,
    "entity_resolution": 1440,
    "match_outcomes": 720,
    "market_graph_refresh": 1440,
    "market_sanctions_refresh": 10080,
    "portfolio_sentinel": 10080,
    "fundsense_ingest": 360,
    "investsense_ingest": 720,
    "watchtower_refresh": 120,
    "surety_opportunities": 720,
    "kimdis_notices_active": 360,
    "isupplies_discovery": 10080,
    "ted_notices": 1440,
    "funding_calls": 1440,
}

# Jobs that do not currently write crawler_runs; visible here so nobody assumes
# a green dashboard means they ran.
UNRECORDED = (
    "intel_watch", "match_drain", "graph_cycle", "tender_graph",
    "spikes_prewarm", "knowledge_recovery", "ingestion_recovery",
    "agent_deadline_sweep", "stale_runs_janitor",
)

COLLECTIONS = (
    "tenders", "matches", "kimdis_contracts", "awards", "invest_signals",
    "invest_financials", "market_companies", "market_graph_edges",
    "agent_reports", "intel_watch_hits", "intel_keyword_sets", "events",
    "fs_opportunities", "fs_funded_projects", "funding_calls",
)


def _aware(value):
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def collect() -> dict:
    db = get_db()
    now = datetime.now(timezone.utc)
    sources = []
    stale = 0
    for source, expected in EXPECTED.items():
        last_ok = await db["crawler_runs"].find_one(
            {"source": source, "status": "succeeded"},
            sort=[("started_at", -1)])
        last_any = await db["crawler_runs"].find_one(
            {"source": source}, sort=[("started_at", -1)])
        ok_at = _aware((last_ok or {}).get("started_at"))
        age = round((now - ok_at).total_seconds() / 60, 1) if ok_at else None
        # Two missed cycles + grace is stale.
        state = ("NO_SUCCESS" if age is None else
                 "STALE" if age > expected * 2 + 15 else "OK")
        if state != "OK":
            stale += 1
        sources.append({
            "source": source, "expected_minutes": expected, "age_minutes": age,
            "state": state,
            "last_status": (last_any or {}).get("status"),
            "last_run_at": _aware((last_any or {}).get("started_at")),
        })
    collections = {}
    for name in COLLECTIONS:
        collections[name] = await db[name].count_documents({})
    return {
        "at": now,
        "sources": sources,
        "stale_count": stale,
        "unrecorded_jobs": list(UNRECORDED),
        "collections": collections,
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    report = await collect()
    if args.json:
        print(json.dumps(report, default=str, ensure_ascii=False, indent=2))
    else:
        print("AUDIT", report["at"].isoformat())
        for row in report["sources"]:
            print(
                f"{row['state']:10} {row['source']:28} "
                f"expected={row['expected_minutes']:>5}m "
                f"age={row['age_minutes']} last={row['last_status']}")
        print("UNRECORDED", ", ".join(report["unrecorded_jobs"]))
    return 1 if args.strict and report["stale_count"] else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
