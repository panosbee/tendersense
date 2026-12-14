"""Dark Wing runtime orchestrator — collect → triage → synthesis (ISOLATED).

One full cycle, called by the scheduler job (darkweb_cycle):
  1. DarkWebCollector.collect_now()  → raw signals → dirty pool
  2. DarkWhisperEngine._synthesis_cycle() → triage → synthesis → routing

ΑΡΧΕΣ (ίδιες με το XDART port):
  • CLEARNET-ONLY — μόνο δημόσιες πηγές.
  • DIRTY POOL isolation — ΠΟΤΕ ανάμειξη με verified data.
  • Fail-closed — guard εδώ ΚΑΙ στον scheduler job (defence-in-depth!).
  • Όλα lazy-constructed — μηδέν import-time side effects.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


async def run_darkweb_cycle() -> dict[str, Any]:
    """Run one complete Dark Wing cycle. Returns stats (fail-safe)."""
    from backend.config import get_settings

    if not getattr(get_settings(), "darkweb_enabled", False):
        return {"skipped": "darkweb_disabled"}

    from backend.core.investsense.dark_triage import (
        DarkSignalTriage,
        TenderSenseDarkLLM,
    )
    from backend.core.investsense.darkweb import DarkWebCollector, DirtyPool
    from backend.core.investsense.darkwhisper import DarkWhisperEngine
    from backend.db.mongo import get_db

    db = get_db()
    llm = TenderSenseDarkLLM()
    pool = DirtyPool(db)
    triage = DarkSignalTriage(pool, llm)
    collector = DarkWebCollector(pool)
    whisper = DarkWhisperEngine(
        llm=llm,
        proactive_engine=None,  # v1: degradation (persist + log)
        mongo_store=None,
        mongo_db=db,
        dirty_pool=pool,
        triage=triage,
        collector=collector,
    )
    await whisper.ensure_indexes()

    inserted = await collector.collect_now()

    # Entity linking — ο γράφος διαβάζει τα dark signals («αφορά εταιρεία
    # που ΞΕΡΟΥΜΕ!») — deterministic, μηδέν LLM!
    from backend.core.investsense.darkweb_linking import link_pool_signals

    linking = await link_pool_signals(db)

    # 🚨 V3: ΑΥΤΟ-ALERTS — νέα verified links → ΕΝΕΡΓΑ tenders → Telegram!
    from backend.core.investsense.darkweb_alerts import (
        alert_new_linked_tenders,
    )

    alert_stats = await alert_new_linked_tenders(db)

    await whisper._synthesis_cycle()

    stats: dict[str, Any] = {
        "collected_inserted": inserted,
        "linking": linking,
        "tender_alerts": alert_stats,
        "pool": await pool.stats(),
        "triage": triage.stats(),
        "syntheses_total": whisper._total_syntheses,
        "yes_fed": whisper._total_yes_fed,
        "maybe_dormant": whisper._total_maybe_dormant,
    }
    logger.info(
        "Dark Wing cycle: inserted=%s untriaged=%s syntheses=%s",
        inserted,
        stats["pool"].get("untriaged"),
        stats["syntheses_total"],
    )
    return stats
