"""Benchmark κάλυψης ενεργών διαγωνισμών — ο υπ' αριθμόν 1 δείκτης υγείας.

Συγκρίνει:
1. Ενεργές προκηρύξεις που έχουμε στο kimdis_notices (deadline >= σήμερα,
   μη ακυρωμένες, μη τροποποιητικές) — και πόσες από αυτές είναι ΕΣΗΔΗΣ.
2. Δ.2.1 διακηρύξεις που δημοσίευσε η Διαύγεια το τελευταίο 30ήμερο
   (proxy για το συνολικό «ενεργό pipeline» της αγοράς).

Χρήση:
    python -m scripts.coverage_benchmark

Αποθηκεύει το αποτέλεσμα στο bi_coverage_benchmark (τελευταίο κρατάμε)
για εμφάνιση στο /admin. Αν η κάλυψη < όριο → εγγράφεται flag για alert.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

from backend.core.crawler.diavgeia import DECISION_TYPE_PROCUREMENT, search_decisions
from backend.db.mongo import close_client, get_db

BENCH_COLLECTION = "bi_coverage_benchmark"
MIN_COVERAGE_PCT = 50.0  # κάτω από αυτό → alert


async def run() -> dict:
    db = get_db()
    now = datetime.now(UTC)

    # 1) Δικά μας: ενεργές προκηρύξεις
    q = {
        "final_submission_date": {"$gte": now},
        "cancelled": False,
        "is_amendment": False,
    }
    our_active = await db.kimdis_notices.count_documents(q)
    our_esidis = await db.kimdis_notices.count_documents({
        **q, "digital_platform.value": {"$regex": "^ΕΣΗΔΗΣ"},
    })
    # Πόσες έχουν και systemic number (υποβολή μέσω ηλεκτρονικού διαγωνισμού)
    our_with_systemic = await db.kimdis_notices.count_documents({
        **q, "systemic_numbers.0": {"$exists": True},
    })

    # 2) Διαύγεια Δ.2.1 τελευταίες 30 ημέρες (proxy συνολικής αγοράς)
    since = now - timedelta(days=30)
    summaries = await search_decisions(
        since=since, until=now,
        decision_type_label=DECISION_TYPE_PROCUREMENT,
        max_pages=50,  # το μέτρο: ~30 ημέρες δημοσιεύσεων
    )
    diavgeia_30d = len(summaries)

    coverage_pct = round(100.0 * our_active / diavgeia_30d, 1) if diavgeia_30d else None
    doc = {
        "built_at": now,
        "our_active_notices": our_active,
        "our_esidis_notices": our_esidis,
        "our_with_systemic_number": our_with_systemic,
        "diavgeia_d21_last_30d": diavgeia_30d,
        "coverage_pct": coverage_pct,
        "alert": bool(coverage_pct is not None and coverage_pct < MIN_COVERAGE_PCT),
    }
    await db[BENCH_COLLECTION].delete_many({})
    await db[BENCH_COLLECTION].insert_one(doc)
    logger.info(
        "coverage: ours={} (esidis={}) vs diavgeia_30d={} => {}{}",
        our_active, our_esidis, diavgeia_30d,
        coverage_pct, " — ΑΝΕΠΑΡΚΗΣ ΚΑΛΥΨΗ" if doc["alert"] else "",
    )
    print(doc)
    await close_client()
    return doc


if __name__ == "__main__":
    asyncio.run(run())
