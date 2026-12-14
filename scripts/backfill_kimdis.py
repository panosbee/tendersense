"""Backfill ΚΗΜΔΗΣ Open Data — ιστορικές συμβάσεις + εντολές πληρωμών.

Χρήση:
    python -m scripts.backfill_kimdis --years 2 --kinds contract,payment
    python -m scripts.backfill_kimdis --years 5 --kinds contract --window-days 15 --limit-windows 3

Resumable σε επίπεδο ΣΕΛΙΔΑΣ: η πρόοδος αποθηκεύεται στο Mongo
(kimdis_sync_state, key=backfill:<kind>) μετά από κάθε σελίδα. Μπορείς να
το διακόψεις και να το ξαναξεκινήσεις όσες φορές θες.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

from backend.core.crawler.kimdis_sync import sync_window
from backend.db.mongo import close_client
from backend.db.repositories import kimdis_repo

MAX_WINDOW_ATTEMPTS = 8
RETRY_BACKOFF_SEC = 90


def _windows(date_from: date, date_to: date, step_days: int) -> list[tuple[date, date]]:
    out: list[tuple[date, date]] = []
    cur = date_from
    while cur < date_to:
        end = min(cur + timedelta(days=step_days), date_to)
        out.append((cur, end))
        cur = end + timedelta(days=1)
    return out


async def run(args: argparse.Namespace) -> int:
    today = datetime.now(timezone.utc).date()
    date_from = today - timedelta(days=int(args.years * 365.25))
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]

    for kind in kinds:
        state = await kimdis_repo.get_sync_state("backfill", kind)
        cursor = date_from
        start_page = 0
        if state and state.get("cursor_date"):
            try:
                cursor = date.fromisoformat(state["cursor_date"])
                start_page = int(state.get("resume_page") or 0)
                logger.info(
                    "backfill {}: resuming from cursor {} page {}",
                    kind, cursor, start_page,
                )
            except ValueError:
                pass

        windows = _windows(cursor, today, args.window_days)
        if args.limit_windows:
            windows = windows[: args.limit_windows]

        done = 0
        for i, (df, dt) in enumerate(windows, start=1):
            logger.info(
                "backfill {} [{}/{}] window {}..{} (start page {})",
                kind, i, len(windows), df, dt, start_page,
            )

            async def _progress(k, page, total_pages, kind_stats) -> None:
                await kimdis_repo.set_sync_state("backfill", kind, {
                    "cursor_date": df.isoformat(),
                    "window_to": dt.isoformat(),
                    "resume_page": page + 1 if page < total_pages - 1 else 0,
                    "total_pages": total_pages,
                    "last_stats": kind_stats,
                })
                if (page + 1) % 20 == 0:
                    logger.info(
                        "backfill {} progress: page {}/{} fetched={} inserted={}",
                        kind, page + 1, total_pages,
                        kind_stats["fetched"], kind_stats["inserted"],
                    )

            # Το κρατικό API ρίχνει connection drops — δοκίμασε το παράθυρο
            # μέχρι MAX_WINDOW_ATTEMPTS φορές με backoff αντί να βγει.
            attempts = 0
            while True:
                try:
                    stats = await sync_window(
                        date_from=df, date_to=dt, kinds=(kind,),
                        start_page=start_page, on_progress=_progress,
                    )
                except Exception as exc:  # noqa: BLE001
                    attempts += 1
                    logger.exception(
                        "backfill {} window {}..{} crashed (attempt {}/{}): {}",
                        kind, df, dt, attempts, MAX_WINDOW_ATTEMPTS, exc,
                    )
                    if attempts >= MAX_WINDOW_ATTEMPTS:
                        break
                    await asyncio.sleep(RETRY_BACKOFF_SEC * attempts)
                    continue
                k_stats = stats.get(kind) or {}
                if k_stats.get("last_failed_page") is not None:
                    attempts += 1
                    logger.warning(
                        "backfill {} window {}..{} failed at page {} (attempt {}/{}) — retry σε {}s",
                        kind, df, dt, k_stats["resume_page"],
                        attempts, MAX_WINDOW_ATTEMPTS, RETRY_BACKOFF_SEC * attempts,
                    )
                    if attempts >= MAX_WINDOW_ATTEMPTS:
                        logger.error(
                            "backfill {} window {}..{} εγκαταλείφθηκε μετά από {} προσπάθειες — resume later",
                            kind, df, dt, MAX_WINDOW_ATTEMPTS,
                        )
                        break
                    start_page = int(k_stats.get("resume_page") or 0)
                    await asyncio.sleep(RETRY_BACKOFF_SEC * attempts)
                    continue
                # Επιτυχία — επόμενο παράθυρο από την αρχή
                start_page = 0
                break

            if attempts >= MAX_WINDOW_ATTEMPTS:
                break
            done += 1
            await kimdis_repo.set_sync_state("backfill", kind, {
                "cursor_date": dt.isoformat(),
                "resume_page": 0,
                "windows_done": done,
                "last_stats": k_stats,
            })
            logger.info(
                "backfill {} window done: fetched={} inserted={} — cursor {}",
                kind, k_stats.get("fetched"), k_stats.get("inserted"), dt,
            )

        final = await kimdis_repo.get_sync_state("backfill", kind)
        cursor_s = final.get("cursor_date") if final else "n/a"
        print(f"[{kind}] windows completed this run: {done}; cursor: {cursor_s}")

    await close_client()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="KIMDIS Open Data backfill")
    parser.add_argument("--years", type=int, default=2, help="Βάθος ιστορικού (default 2)")
    parser.add_argument("--kinds", type=str, default="contract,payment",
                        help="Comma-separated: contract,payment,auction")
    parser.add_argument("--window-days", type=int, default=15,
                        help="Μέγεθος παραθύρου σε ημέρες (≤180, default 15)")
    parser.add_argument("--limit-windows", type=int, default=0,
                        help="Μέγιστα παράθυρα ανά run (0 = όλα)")
    args = parser.parse_args()
    args.window_days = min(args.window_days, 180)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
