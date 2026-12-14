"""Dedicated heavy worker για rematch — τρέχει ως ξεχωριστό systemd service.

ΓΙΑΤΙ ξεχωριστό process:
- **Δικό του LLM semaphore** → τα rematch calls ΔΕΝ πεινάνε το UI/chat/agents.
- **Parallel jobs** (rematch_worker_concurrency) — όχι σειριακά.
- **Ωράριο**: ΜΟΝΟ Δευ 06:00 → Παρ 15:00 (Europe/Athens) — Σαβ/Κυρ off.

Τα jobs έρχονται από την ουρά `rematch_queue` (enqueue_rematch από triggers).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger  # noqa: E402


async def _run_one(job: dict) -> None:
    from backend.core.matching.rematch_queue import finish_rematch
    from backend.core.matching.service import rematch_user

    user_id = job.get("user_id")
    try:
        reason = str(job.get("reason") or "")
        quick_reasons = {"ai_verify", "catalog_scan",
                         "catalog_scan_detached", "catalog_change"}
        if reason in quick_reasons:
            from backend.core.matching.quick_match import (
                quick_match_products,
                quick_match_user,
            )
            from backend.core.matching.verify_pending import (
                verify_pending_user,
            )

            if job.get("skus"):
                await quick_match_products(user_id, job.get("skus"))
            else:
                await quick_match_user(user_id)
            result = await verify_pending_user(user_id)
        else:
            result = await rematch_user(user_id, skus=job.get("skus"))
        await finish_rematch(job["_id"], result=dict(result))
        logger.info("rematch worker: done user={} result={}", user_id, result)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("rematch worker: failed user={}", user_id)
        await finish_rematch(job["_id"], error=f"{type(exc).__name__}: {exc}")


async def main() -> None:
    from backend.config import get_settings
    from backend.core.matching.rematch_queue import claim_next_rematch
    from backend.core.matching.rematch_window import rematch_window_open

    settings = get_settings()
    concurrency = max(1, int(settings.rematch_worker_concurrency))
    interval = max(5, int(settings.rematch_worker_interval_sec))
    logger.info("rematch worker: started (concurrency={}, interval={}s)",
                concurrency, interval)

    # Deploy/restart: τα running jobs είναι orphaned (ένας μόνο worker).
    try:
        from backend.db.mongo import get_db
        res = await get_db()["rematch_queue"].update_many(
            {"status": "running"},
            {"$set": {"status": "pending", "error": None}})
        if res.modified_count:
            logger.info("rematch worker: reset {} orphaned jobs",
                        res.modified_count)
    except Exception as exc:  # noqa: BLE001
        logger.warning("rematch worker: orphan reset failed: {}", exc)

    running: set[asyncio.Task] = set()
    while True:
        try:
            if settings.rematch_window_enabled and not rematch_window_open():
                await asyncio.sleep(120)
                continue

            while len(running) < concurrency:
                job = await claim_next_rematch()
                if not job:
                    break
                logger.info(
                    "rematch worker: claimed user={} skus={} reason={}",
                    job.get("user_id"), job.get("skus"), job.get("reason"),
                )
                task = asyncio.create_task(_run_one(job))
                running.add(task)
                task.add_done_callback(running.discard)

            await asyncio.sleep(5 if running else interval)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("rematch worker: loop error")
            await asyncio.sleep(30)


if __name__ == "__main__":
    asyncio.run(main())
