"""Dedicated heavy collector/analytics worker.

The APScheduler process must stay responsive. This process owns the CPU/IO-heavy
jobs that used to starve its event loop (graph builds, backfills, discovery,
FundSense/InvestSense ingest). It runs one job at a time and records its state in
``crawler_runs`` through the existing job functions.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger  # noqa: E402

from backend.db.mongo import get_db  # noqa: E402


def _jobs():
    from backend.core.crawler import scheduler as s

    # User-facing freshness first: financials/enrichment, participation,
    # pre-tender, notices. Analytics backfills (bi/entity) run after those.
    return [
        ("financials_backfill", s._job_financials_backfill,
         timedelta(minutes=30), "financials_backfill"),
        ("market_graph_enrich", s._job_market_graph_enrich,
         timedelta(minutes=60), "market_graph_enrich"),
        ("participation_extract", s._job_participation_extract,
         timedelta(hours=3), "participation_extract"),
        ("scout", s._job_scout, timedelta(minutes=150), "scout"),
        ("kimdis_notices_active", s._job_kimdis_notices_active,
         timedelta(hours=6), "kimdis_notices_active"),
        ("fundsense_ingest", s._job_fundsense_ingest, timedelta(hours=6),
         "fundsense_ingest"),
        ("investsense_ingest", s._job_investsense_ingest, timedelta(hours=12),
         "investsense_ingest"),
        ("graph_cycle", s._job_graph_cycle, timedelta(hours=3), None),
        ("tender_graph", s._job_tender_graph, timedelta(hours=6), None),
        ("market_graph_refresh", s._job_market_graph_refresh,
         timedelta(days=1), "market_graph_refresh"),
        ("market_sanctions_refresh", s._job_market_sanctions_refresh,
         timedelta(days=7), "market_sanctions_refresh"),
        ("portfolio_sentinel", s._job_portfolio_sentinel,
         timedelta(days=7), "portfolio_sentinel"),
        ("isupplies_discovery", s._job_isupplies_discovery,
         timedelta(days=7), "isupplies_discovery"),
        ("bi_compute", s._job_bi_compute, timedelta(hours=24), "bi_compute"),
        ("entity_resolution", s._job_entity_resolution, timedelta(hours=24),
         "entity_resolution"),
    ]


async def _next_due():
    db = get_db()
    out = {}
    now = datetime.now(timezone.utc)
    for name, fn, interval, source in _jobs():
        due = now + timedelta(seconds=15)
        if source:
            last = await db["crawler_runs"].find_one(
                {"source": source, "status": "succeeded"},
                sort=[("started_at", -1)])
            last_at = (last or {}).get("started_at")
            if last_at is not None:
                if last_at.tzinfo is None:
                    last_at = last_at.replace(tzinfo=timezone.utc)
                due = last_at + interval
        out[name] = (fn, interval, due)
    return out


async def main() -> None:
    from backend.config import get_settings

    s = get_settings()
    logger.info("collector worker: started")
    jobs = await _next_due()
    while True:
        now = datetime.now(timezone.utc)
        ran = False
        for name, (fn, interval, due) in list(jobs.items()):
            if now < due:
                continue
            logger.info("collector worker: running {}", name)
            try:
                await asyncio.wait_for(
                    fn(), timeout=float(s.heavy_job_timeout_sec or 1800))
                logger.info("collector worker: done {}", name)
            except asyncio.TimeoutError:
                logger.error("collector worker: timeout {}", name)
            except Exception as exc:  # noqa: BLE001
                logger.exception("collector worker: failed {}: {}", name, exc)
            jobs[name] = (fn, interval, datetime.now(timezone.utc) + interval)
            ran = True
            break
        await asyncio.sleep(5 if ran else 30)


if __name__ == "__main__":
    asyncio.run(main())
