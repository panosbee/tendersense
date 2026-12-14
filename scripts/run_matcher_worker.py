"""Dedicated matching drain worker.

The web/scheduler processes own HTTP/crawling; this process continuously drains
the crawler and match queues so a large ingest (e.g. KIMDIS notices) does not
wait for a 2-minute APScheduler slot or block the scheduler event loop.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger  # noqa: E402


async def main() -> None:
    from backend.core.crawler.pending_queue import drain_pending
    from backend.core.crawler.scheduler import _job_match_drain
    from backend.core.matching.rerank_control import update_from_queue
    from backend.db.mongo import get_db

    async def _drain_lane(lane: str, *, budget: int, deadline: int) -> None:
        stats = await drain_pending(
            budget=budget, deadline_sec=deadline,
            lease_key=f"crawler_pending_{lane}", lane=lane)
        if stats.get("processed"):
            logger.info("matcher worker: {} lane {}", lane, stats)

    async def _lane_loop(lane: str, *, budget: int, deadline: int) -> None:
        while True:
            try:
                await _drain_lane(lane, budget=budget, deadline=deadline)
            except Exception as exc:  # noqa: BLE001
                logger.exception("matcher worker: {} lane failed: {}", lane, exc)
            await asyncio.sleep(5)

    async def _match_loop() -> None:
        while True:
            try:
                await _job_match_drain()
            except Exception as exc:  # noqa: BLE001
                logger.exception("matcher worker: match drain failed: {}", exc)
            await asyncio.sleep(10)

    async def _control_loop() -> None:
        while True:
            try:
                await update_from_queue(get_db())
            except Exception as exc:  # noqa: BLE001
                logger.exception("matcher worker: rerank control failed: {}", exc)
            await asyncio.sleep(30)

    logger.info("matcher worker: started")
    # Independent consumers: fresh work cannot be blocked by backfill, and
    # the legacy pending_match queue has its own loop.
    await asyncio.gather(
        _lane_loop("fresh", budget=20, deadline=90),
        _lane_loop("backfill", budget=40, deadline=300),
        _match_loop(),
        _control_loop(),
    )


if __name__ == "__main__":
    asyncio.run(main())
