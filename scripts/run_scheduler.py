"""Standalone scheduler process — runs all background jobs without the API server.

Usage:
    python -m scripts.run_scheduler
"""
from __future__ import annotations

import asyncio
import signal

from loguru import logger

from backend.db.mongo import ping, close_client
from backend.db.indexes import ensure_indexes
from backend.core.crawler.scheduler import start_scheduler, shutdown_scheduler
from backend.core.crawler.http import close_all_clients
from backend.logging_setup import setup_logging

setup_logging()


async def main() -> None:
    logger.info("Scheduler process starting...")
    await ping()
    logger.info("MongoDB OK")
    await ensure_indexes()

    start_scheduler()
    logger.info("Scheduler running — Ctrl+C to stop")

    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            # Windows does not support add_signal_handler for SIGTERM
            pass

    try:
        await stop_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        logger.info("Scheduler shutting down...")
        shutdown_scheduler()
        await close_all_clients()
        await close_client()
        logger.info("Scheduler stopped.")


if __name__ == "__main__":
    asyncio.run(main())
