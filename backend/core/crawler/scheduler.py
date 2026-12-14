"""APScheduler-based periodic crawler.

Started/stopped via FastAPI lifespan in `backend/main.py`.

Jobs:
- ``isupplies_active``     — every ``crawler_active_interval_min`` minutes
- ``isupplies_completed``  — every ``crawler_completed_interval_hours`` hours
- ``diavgeia_active``      — every ``crawler_diavgeia_interval_min`` minutes
- ``kimdis_active``        — every ``crawler_kimdis_interval_min`` minutes
- ``eshdis_active``        — every ``crawler_eshdis_interval_min`` minutes
- ``enrich_details``       — every 30 minutes (fast, IO-bound)
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger

from backend.config import get_settings
from backend.core.agents.auto_runner import auto_run_agents
from backend.core.agents.insights_digest import sweep_insights_digests
from backend.core.crawler.dedup import run_dedup_sweep
from backend.core.crawler.isupplies_discovery import discover_isupplies
from backend.core.crawler.service import (
    crawl_all_isupplies,
    crawl_diavgeia_window,
    crawl_eshdis_window,
    crawl_kimdis_window,
    enrich_pending_details,
)
from backend.core.jobs.runtime import run_exclusive_heavy_job
from backend.core.notifications.admin_alerts import sweep_admin_alerts
from backend.core.notifications.priority import sweep_priority_alerts
from backend.core.notifications.service import sweep_all_users, sweep_deadline_reminders
from backend.core.watchlist.sweep import sweep_watchlists
from backend.db.repositories import crawler_run_repo
from backend.db.mongo import get_db

_CHAIN_BUILD_LOCK = asyncio.Lock()

_scheduler: AsyncIOScheduler | None = None
_HEARTBEAT_STOP = threading.Event()
_HEARTBEAT_THREAD: threading.Thread | None = None
_HEARTBEAT_PATH = "/var/www/tendersense/storage/tendersense_scheduler_heartbeat"


async def _record_scheduler_run(
    source: str,
    params: dict[str, Any],
    action: Callable[[], Awaitable[dict[str, Any]]],
    *,
    exclusive: bool = True,
    max_interval_minutes: int = 30,
    timeout_sec: float | None = None,
) -> dict[str, Any]:
    from backend.api.health import record_job_failure as _fail
    from backend.api.health import record_job_ok as _ok

    run_id = await crawler_run_repo.start_run(
        source=source,
        trigger="scheduler",
        params=params,
    )
    try:
        if exclusive:
            kwargs: dict[str, Any] = {}
            if timeout_sec is not None:
                kwargs["timeout_sec"] = timeout_sec
            stats = await run_exclusive_heavy_job(
                f"scheduler.{source}", action, **kwargs)
        else:
            # Light jobs (alerts/reminders/notifications) ΔΕΝ μοιράζονται το
            # global heavy lock — αλλιώς στέκονται στην ουρά πίσω από τα
            # crawls (kimdis/διαύγεια) για 10-20 λεπτά κάθε κύκλο.
            stats = await action()
        await crawler_run_repo.finish_run(run_id, stats=stats)
        _ok(source, max_interval_minutes=max_interval_minutes)
        return stats
    except Exception as exc:
        await crawler_run_repo.finish_run(run_id, error=f"{type(exc).__name__}: {exc}")
        _fail(source, str(exc), max_interval_minutes=max_interval_minutes)
        raise


async def _job_isupplies_active() -> None:
    logger.info("scheduler: iSupplies active sweep starting")
    try:
        results = await run_exclusive_heavy_job(
            "scheduler.isupplies_active",
            lambda: crawl_all_isupplies(listing_kind="active", trigger="scheduler"),
            # ⏱️ Το internal budget = 1200s (crawler_isupplies_run_budget_sec!) —
            # το default heavy timeout (900s) το ΕΚΟΒΕ στη μέση → 48 «αποτυχίες»!
            timeout_sec=1500,
        )
        ok = sum(1 for r in results if "error" not in r)
        logger.info(
            "scheduler: iSupplies active sweep done — {}/{} authorities ok",
            ok, len(results),
        )
    except Exception as e:
        logger.exception("scheduler: iSupplies active sweep failed: {}", e)


async def _job_isupplies_completed() -> None:
    logger.info("scheduler: iSupplies completed sweep starting")
    try:
        await run_exclusive_heavy_job(
            "scheduler.isupplies_completed",
            lambda: crawl_all_isupplies(listing_kind="completed", trigger="scheduler"),
            timeout_sec=1500,  # ίδιο σκεπτικό με το active (budget 1200s!)
        )
    except Exception as e:
        logger.exception("scheduler: iSupplies completed sweep failed: {}", e)


async def _job_diavgeia_active() -> None:
    settings = get_settings()
    logger.info("scheduler: Diavgeia active sweep starting")
    try:
        stats = await run_exclusive_heavy_job(
            "scheduler.diavgeia_active",
            lambda: crawl_diavgeia_window(
                days=settings.crawler_diavgeia_window_days,
                # Ευγενικό στο diavgeia: 8 in-flight = «server disconnected»
                # (μας κόβει!) — 4 + 60 details/κύκλο· τα υπόλοιπα τα παίρνει
                # το enrich_details job (ο σχεδιασμός το προβλέπει!).
                detail_concurrency=4,
                max_details=60,
                trigger="scheduler",
            ),
        )
        logger.info(
            "scheduler: Diavgeia active sweep done — discovered={} indexed={} matches={}",
            stats.get("discovered", 0),
            stats.get("indexed", 0),
            stats.get("matches_persisted", 0),
        )
    except Exception as e:
        logger.exception("scheduler: Diavgeia active sweep failed: {}", e)


async def _job_kimdis_active() -> None:
    settings = get_settings()
    logger.info("scheduler: KIMDIS active sweep starting")
    try:
        stats = await run_exclusive_heavy_job(
            "scheduler.kimdis_active",
            lambda: crawl_kimdis_window(
                days=settings.crawler_kimdis_window_days,
                max_records=settings.crawler_kimdis_max_records,
                trigger="scheduler",
            ),
        )
        logger.info(
            "scheduler: KIMDIS active sweep done — discovered={} indexed={} matches={}",
            stats.get("discovered", 0),
            stats.get("indexed", 0),
            stats.get("matches_persisted", 0),
        )
    except Exception as e:
        logger.exception("scheduler: KIMDIS active sweep failed: {}", e)


async def _job_eshdis_active() -> None:
    settings = get_settings()
    logger.info("scheduler: ESIDIS active sweep starting")
    try:
        stats = await run_exclusive_heavy_job(
            "scheduler.eshdis_active",
            lambda: crawl_eshdis_window(
                days=settings.crawler_eshdis_window_days,
                max_records=settings.crawler_eshdis_max_records,
                trigger="scheduler",
            ),
        )
        logger.info(
            "scheduler: ESIDIS active sweep done — discovered={} indexed={} matches={}",
            stats.get("discovered", 0),
            stats.get("indexed", 0),
            stats.get("matches_persisted", 0),
        )
    except Exception as e:
        logger.exception("scheduler: ESIDIS active sweep failed: {}", e)


async def _job_scheduler_heartbeat() -> None:
    """Write a tiny liveness heartbeat for the external watchdog.

    The watchdog cannot rely on the web /api/health (web workers do not own
    APScheduler). This file is updated by the scheduler event loop every minute;
    a stale/missing file means the scheduler is dead or blocked.
    """
    try:
        from pathlib import Path as _Path
        _Path("/var/www/tendersense/storage/tendersense_scheduler_heartbeat").write_text(
            datetime.now(timezone.utc).isoformat(), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        logger.warning("scheduler heartbeat write failed: {}", exc)


def _heartbeat_writer() -> None:
    """Write process liveness from a daemon thread, independent of the loop.

    Heavy CPU/IO jobs can block the asyncio loop for minutes. That must not be
    mistaken for a dead scheduler; the watchdog still restarts a dead process
    because this thread cannot run after process exit.
    """
    from pathlib import Path as _Path

    while not _HEARTBEAT_STOP.is_set():
        try:
            _Path(_HEARTBEAT_PATH).write_text(
                datetime.now(timezone.utc).isoformat(), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler heartbeat thread write failed: {}", exc)
        _HEARTBEAT_STOP.wait(30)


def _start_heartbeat_thread() -> None:
    global _HEARTBEAT_THREAD
    if _HEARTBEAT_THREAD is not None and _HEARTBEAT_THREAD.is_alive():
        return
    _HEARTBEAT_STOP.clear()
    _HEARTBEAT_THREAD = threading.Thread(
        target=_heartbeat_writer, name="tendersense-scheduler-heartbeat",
        daemon=True)
    _HEARTBEAT_THREAD.start()


async def _job_intel_watch() -> None:
    """Keyword watch — per-org/per-tender sets πάνω στα dark signals.

    Σκανάρει τα πρόσφατα signals με τα keywords κάθε set, κρατά hits και
    στέλνει Telegram alert για σοβαρά (credibility ≥ threshold).
    """
    from backend.core.investsense.intel_watch import run_watch_cycle

    try:
        stats = await run_watch_cycle(get_db())
        if stats.get("new_hits") or stats.get("alerts"):
            logger.info("scheduler: intel watch {}", stats)
    except Exception as exc:  # noqa: BLE001
        logger.exception("scheduler: intel watch failed: {}", exc)


async def _job_match_drain() -> None:
    """Ασύγχρονο matching των tenders που κατέβασαν οι crawlers.

    Τρέχει ανεξάρτητα από τα crawl jobs (δικό του heavy lane) ώστε ο
    κύκλος των πηγών να μην μπλοκάρει από Chroma/rerank/AI gate.
    """
    from backend.core.matching.pending_queue import drain_pending_matches
    from backend.core.matching.service import match_tenders

    try:
        stats = await drain_pending_matches(
            get_db(), match_tenders, batch=80,
            lease_key="pending_match")
        if stats.get("drained"):
            logger.info("scheduler: match drain {}", stats)
    except Exception as exc:  # noqa: BLE001
        logger.exception("scheduler: match drain failed: {}", exc)


async def _job_enrich_details() -> None:
    try:
        stats = await _record_scheduler_run(
            "enrich_details",
            {"batch_size": 40},
            lambda: enrich_pending_details(batch_size=40),
            exclusive=False,
        )
        if stats["checked"]:
            logger.info(
                "scheduler: enrichment checked={} updated={}",
                stats["checked"], stats["updated"],
            )
    except Exception as e:
        logger.exception("scheduler: enrichment failed: {}", e)


async def _job_portfolio_snapshots() -> None:
    """Ημερήσιο snapshot του pipeline (Company BI) — ιστορικό για trend/portfolio."""
    try:
        from backend.core.company_bi.snapshots import snapshot_all
        from backend.db.mongo import get_db

        async def _run() -> dict[str, Any]:
            return await snapshot_all(get_db())

        stats = await _record_scheduler_run(
            "portfolio_snapshots", {}, _run,
            exclusive=False, max_interval_minutes=36 * 60,
        )
        logger.info(
            "scheduler: portfolio snapshots — users={} open_items={}",
            stats.get("users", 0), stats.get("open_items", 0),
        )
    except Exception as e:
        logger.exception("scheduler: portfolio snapshots failed: {}", e)


async def _job_participation_extract() -> None:
    """Budgeted participation extraction (Διαύγεια πρακτικά → tender_participants)."""
    try:
        from backend.core.company_bi.participation_job import extract_batch
        from backend.db.mongo import get_db

        settings = get_settings()

        async def _run() -> dict[str, Any]:
            return await extract_batch(get_db(), settings.participation_extract_budget)

        stats = await _record_scheduler_run(
            "participation_extract", {}, _run,
            exclusive=False, max_interval_minutes=12 * 60,
        )
        logger.info("scheduler: participation extract: {}", stats)
    except Exception as e:
        logger.exception("scheduler: participation extract failed: {}", e)


async def _job_match_outcomes() -> None:
    """Auto-outcome closer: ΑΦΜ χρήστη × ΚΗΜΔΗΣ → won / awarded_elsewhere.

    Light job (μόνο Mongo queries) — τρέχει εκτός heavy lane."""
    try:
        from backend.core.company_bi.outcomes import close_outcomes_all
        from backend.db.mongo import get_db

        async def _run() -> dict[str, Any]:
            return await close_outcomes_all(get_db(), apply=True)

        stats = await _record_scheduler_run(
            "match_outcomes",
            {"apply": True},
            _run,
            exclusive=False,
            max_interval_minutes=18 * 60,
        )
        logger.info(
            "scheduler: match outcomes done — users={} won={} awarded_elsewhere={}",
            stats.get("users", 0), stats.get("won", 0),
            stats.get("awarded_elsewhere", 0),
        )
    except Exception as e:
        logger.exception("scheduler: match outcomes failed: {}", e)


async def _job_graph_cycle() -> None:
    """ΓΡΑΦΟΣ + TWINS — γρήγορος κύκλος (κάθε 30').

    Η πλήρης αλυσίδα χωρίς «περίμενε το 06:50»:
    νέα Διαύγεια κείμενα → αναγνωριστές (incremental) → γράφος →
    πιθανοτικές συνδέσεις → πίνακας μεταβάσεων → twins → επιλύσεις.
    Όλα ντετερμινιστικά.
    """
    # Κατάλογοι: νέα προϊόντα χωρίς CPV παίρνουν CPV από matches/taxonomy
    # — αλλιώς το Capability Compiler βλέπει ψεύτικο «δεν καλύπτει».
    try:
        from backend.core.matching.catalog_cpv import catalog_cpv_backfill

        stats = await catalog_cpv_backfill()
        if stats.get("filled"):
            logger.info("graph-cycle: catalog cpv filled={}", stats["filled"])
    except Exception as e:
        logger.exception("graph-cycle: catalog cpv failed: {}", e)
    # Πρώτα: κείμενο για ΝΕΑ Διαύγεια διακηρύξεις (PDF) — αλλιώς οι ΟΠΣ
    # τους μένουν κλειδωμένοι μέσα στα PDF.
    try:
        import re

        from backend.core.crawler.identifiers import (
            fetch_diavgeia_pdf_text,
            store_document_identifiers,
        )

        db = get_db()
        recent = await db["tenders"].find(
            {"source": "diavgeia",
             "$or": [{"enriched_text": {"$exists": False}}, {"enriched_text": ""}]}
        ).sort("published_at", -1).limit(30).to_list(30)
        filled = 0
        for d in recent:
            url = d.get("url") or ""
            m = re.search(r"(?:doc|decision/view)/([0-9A-ZΑ-Ω]+)$", url)
            ada = m.group(1) if m else (d.get("source_id") or "")
            if not ada:
                continue
            text, _ = await fetch_diavgeia_pdf_text(ada, max_pages=8)
            if not text:
                continue
            await db["tenders"].update_one(
                {"_id": d["_id"]},
                {"$set": {"enriched_text": text, "identifier_scan_at": None}})
            await store_document_identifiers("tenders", str(d["_id"]), text)
            filled += 1
        if filled:
            logger.info("graph-cycle: diavgeia texts filled={}", filled)
    except Exception as e:
        logger.exception("graph-cycle: diavgeia texts failed: {}", e)

    try:
        from backend.core.crawler.identifiers import sweep_identifiers

        stats = await sweep_identifiers()
        logger.info("graph-cycle: identifiers {}", stats)
    except Exception as e:
        logger.exception("graph-cycle: identifiers failed: {}", e)
    try:
        from backend.core.agent.project_graph import build_projects_from_identifiers

        stats = await build_projects_from_identifiers()
        logger.info("graph-cycle: projects {}", stats)
    except Exception as e:
        logger.exception("graph-cycle: projects failed: {}", e)
    try:
        from backend.core.agent.project_graph import link_uncoded_documents

        stats = await link_uncoded_documents()
        logger.info("graph-cycle: links {}", stats)
    except Exception as e:
        logger.exception("graph-cycle: links failed: {}", e)
    try:
        from backend.core.agent.project_graph import link_contract_lifecycle

        stats = await link_contract_lifecycle()
        logger.info("graph-cycle: contract lifecycle {}", stats)
    except Exception as e:
        logger.exception("graph-cycle: contract lifecycle failed: {}", e)
    # ── Event Ledger (Φάση Α, Ε1) — append-only, idempotent, fail-safe ──
    # Καταγράφει events ΠΑΡΑΛΛΗΛΑ με τον γράφο — ΠΟΤΕ δεν επηρεάζει τον
    # κύκλο: αποτυχία εδώ = log μόνο, ο γράφος συνεχίζει αλώβητος.
    try:
        from backend.core.agent import event_ledger

        db = get_db()
        cursor = db["projects"].find(
            {}, {"key": 1, "stage_history": 1, "contracts": 1, "payments": 1}
        )
        written = 0
        async for p in cursor:
            written += await event_ledger.record_project_events(p)
        if written:
            logger.info("graph-cycle: event ledger +{} events", written)
    except Exception as e:
        logger.exception("graph-cycle: event ledger failed: {}", e)
    try:
        from backend.core.agent.transitions import build_transitions

        stats = await build_transitions()
        logger.info("graph-cycle: transitions {}", stats)
    except Exception as e:
        logger.exception("graph-cycle: transitions failed: {}", e)
    try:
        from backend.core.agent.future_twin.service import refresh_all_twins

        stats = await refresh_all_twins()
        logger.info("graph-cycle: twins {}", stats)
    except Exception as e:
        logger.exception("graph-cycle: twins failed: {}", e)
    try:
        from backend.core.agent.future_twin.resolution import resolve_matured_twins

        stats = await resolve_matured_twins()
        logger.info("graph-cycle: resolutions {}", stats)
    except Exception as e:
        logger.exception("graph-cycle: resolutions failed: {}", e)


async def _job_notifications() -> None:
    try:
        stats = await _record_scheduler_run(
            "notifications_sweep",
            {},
            sweep_all_users,
            exclusive=False,
        )
        if stats.get("users_checked"):
            logger.info(
                "scheduler: notifications users={} telegram={} email={}",
                stats.get("users_checked"),
                stats.get("telegram_sent"),
                stats.get("email_sent"),
            )
    except Exception as e:
        logger.exception("scheduler: notifications sweep failed: {}", e)


async def _job_agents_auto() -> None:
    try:
        stats = await _record_scheduler_run(
            "agents_auto_runner",
            {},
            auto_run_agents,
            exclusive=False,
        )
        if stats.get("checked"):
            logger.info(
                "scheduler: agents auto-runner checked={} analyzed={} priced={} drafted={}",
                stats.get("checked"), stats.get("analyzed"), stats.get("priced"), stats.get("drafted"),
            )
    except Exception as e:
        logger.exception("scheduler: agents auto-runner failed: {}", e)


async def _job_isupplies_discovery() -> None:
    try:
        stats = await _record_scheduler_run(
            "isupplies_discovery",
            {"use_seed": True, "persist": True},
            discover_isupplies,
        )
        if stats.get("found"):
            logger.info(
                "scheduler: iSupplies discovery found={} new={} updated={}",
                stats.get("found"), stats.get("new"), stats.get("updated"),
            )
    except Exception as e:
        logger.exception("scheduler: iSupplies discovery failed: {}", e)


async def _job_dedup_sweep() -> None:
    try:
        stats = await _record_scheduler_run(
            "dedup_sweep",
            {},
            run_dedup_sweep,
        )
        merge = stats.get("merge", {})
        backfill = stats.get("backfill", {})
        if merge.get("merged") or backfill.get("updated"):
            logger.info(
                "scheduler: dedup sweep backfill={} merged={}",
                backfill.get("updated"), merge.get("merged"),
            )
    except Exception as e:
        logger.exception("scheduler: dedup sweep failed: {}", e)


async def _job_pre_tender_index() -> None:
    """Index νέων pre-tender docs (signals/funding/deliberations/TED) στο Qdrant."""
    from backend.core.documents.pre_tender_index import index_pending_pre_tender

    try:
        stats = await _record_scheduler_run(
            "pre_tender_index",
            {},
            lambda: index_pending_pre_tender(limit_per_corpus=200),
            exclusive=False,
            max_interval_minutes=120,
        )
        if stats.get("total_indexed"):
            logger.info("scheduler: pre-tender index {}", stats)
    except Exception as e:
        logger.exception("scheduler: pre-tender index failed: {}", e)


async def _job_scout() -> None:
    """Scout — προληπτική σάρωση pre-tender πηγών ανά χρήστη."""
    from backend.core.scout.service import run_scout

    try:
        stats = await _record_scheduler_run(
            "scout",
            {},
            run_scout,
            max_interval_minutes=max(120, get_settings().scout_interval_minutes * 2),
        )
        logger.info("scheduler: scout {}", stats)
    except Exception as e:
        logger.exception("scheduler: scout failed: {}", e)


async def _job_compliance_refresh() -> None:
    """Νυχτερινό refresh των cached Compliance Matrix όλων των πελατών."""
    from backend.core.agents.compliance_refresh import sweep_compliance_refresh

    try:
        stats = await _record_scheduler_run(
            "compliance_refresh",
            {},
            sweep_compliance_refresh,
            max_interval_minutes=1440,
        )
        logger.info("scheduler: compliance refresh {}", stats)
    except Exception as e:
        logger.exception("scheduler: compliance refresh failed: {}", e)


async def _job_priority_alerts() -> None:
    try:
        stats = await _record_scheduler_run(
            "priority_alerts",
            {},
            sweep_priority_alerts,
            exclusive=False,
        )
        if stats.get("alerts_sent"):
            logger.info(
                "scheduler: priority alerts sent={} (telegram={} email={})",
                stats.get("alerts_sent"),
                stats.get("telegram_sent"),
                stats.get("email_sent"),
            )
    except Exception as e:
        logger.exception("scheduler: priority alerts failed: {}", e)


async def _job_admin_alerts() -> None:
    try:
        stats = await _record_scheduler_run(
            "admin_alerts",
            {},
            sweep_admin_alerts,
            exclusive=False,
        )
        if stats.get("alerts_sent") or stats.get("recovery_sent"):
            logger.info(
                "scheduler: admin alerts sent={} recovery={}",
                stats.get("alerts_sent"),
                stats.get("recovery_sent"),
            )
    except Exception as e:
        logger.exception("scheduler: admin alerts failed: {}", e)


async def _job_deadline_reminders() -> None:
    try:
        stats = await _record_scheduler_run(
            "deadline_reminders",
            {},
            sweep_deadline_reminders,
            exclusive=False,
        )
        if stats.get("telegram_sent") or stats.get("email_sent"):
            logger.info(
                "scheduler: deadline reminders telegram={} email={}",
                stats.get("telegram_sent"),
                stats.get("email_sent"),
            )
    except Exception as e:
        logger.exception("scheduler: deadline reminders failed: {}", e)


async def _job_watchlist_sweep() -> None:
    """Watchlist («Ακολουθώ»): incremental κινήσεις watched οντοτήτων."""
    try:
        stats = await _record_scheduler_run(
            "watchlist_sweep",
            {},
            sweep_watchlists,
            exclusive=False,
            max_interval_minutes=60,
        )
        if stats.get("new_entries"):
            logger.info(
                "scheduler: watchlist sweep new={} users={} notified={}",
                stats.get("new_entries"),
                stats.get("users_with_news"),
                stats.get("notified"),
            )
    except Exception as e:
        logger.exception("scheduler: watchlist sweep failed: {}", e)


async def _job_market_graph_refresh() -> None:
    """Εβδομαδιαίο rebuild του έξυπνου γράφου + PageRank (βλ. build.py)."""
    from backend.core.market_graph.build import refresh_market_graph

    try:
        stats = await _record_scheduler_run(
            "market_graph_refresh",
            {},
            refresh_market_graph,
            max_interval_minutes=10080,  # εβδομαδιαίο
        )
        logger.info(
            "scheduler: market graph refreshed companies={} edges={} "
            "partners={} ranks={}",
            stats.get("companies"), stats.get("edges"),
            stats.get("partner_edges"), stats.get("ranks_companies"),
        )
    except Exception as e:
        logger.exception("scheduler: market graph refresh failed: {}", e)


async def _job_market_graph_enrich() -> None:
    """ΓΕΜΗ ownership enrichment — N εταιρείες/run (throttled 7/min)."""
    from backend.config import get_settings
    from backend.core.market_graph.gemi_owners import enrich_batch

    settings = get_settings()
    batch = max(1, int(getattr(settings, "market_graph_enrich_batch", 30)))

    async def _run() -> dict:
        stats = await enrich_batch(limit=batch)
        if getattr(settings, "gemi_documents_enabled", True):
            from backend.core.investsense.gemi_ownership import (
                enrich_documents_batch,
            )

            try:
                stats["documents"] = await enrich_documents_batch(
                    limit=max(1, int(getattr(
                        settings, "gemi_documents_batch", 2))))
            except Exception as exc:  # noqa: BLE001
                logger.warning("scheduler: gemi documents failed: {}", exc)
                stats["documents"] = {"error": str(exc)[:200]}
        return stats

    try:
        stats = await _record_scheduler_run(
            "market_graph_enrich",
            {},
            _run,
            exclusive=False,
            max_interval_minutes=180,
        )
        docs = stats.get("documents") or {}
        logger.info(
            "scheduler: gemi enrich enriched={} not_found={} edges={} "
            "docs={} queues={} doc_errors={}",
            stats.get("enriched"), stats.get("not_found"),
            stats.get("owner_edges"), docs.get("documents"),
            docs.get("queued"), docs.get("errors"),
        )
    except Exception as e:
        logger.exception("scheduler: gemi enrich failed: {}", e)


async def _job_portfolio_alerts() -> None:
    """🔔 Portfolio alerts — αλλαγές στις εταιρείες του χαρτοφυλακίου (6h)."""
    from backend.core.investsense.portfolio_alerts import (
        sweep_portfolio_alerts,
    )

    try:
        stats = await _record_scheduler_run(
            "portfolio_alerts",
            {},
            lambda: sweep_portfolio_alerts(get_db()),
            exclusive=False,
            max_interval_minutes=1440,
        )
        if stats.get("alerts"):
            logger.info("scheduler: portfolio alerts orgs={} new={}",
                        stats.get("orgs"), stats.get("alerts"))
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: portfolio alerts failed: {}", e)


async def _job_portfolio_sentinel() -> None:
    """Παρακολούθηση Portfolio Sentinel: legacy + org-scoped watches."""
    from backend.core.investsense.sentinel_org import run_all_sentinels

    try:
        stats = await _record_scheduler_run(
            "portfolio_sentinel",
            {},
            run_all_sentinels,
            max_interval_minutes=10080,
        )
        logger.info("scheduler: portfolio sentinel legacy={} orgs={}",
                    stats.get("legacy"), len(stats.get("orgs") or []))
    except Exception as e:
        logger.exception("scheduler: portfolio sentinel failed: {}", e)


async def _job_market_sanctions_refresh() -> None:
    """Εβδομαδιαίο: UN+OFAC → unified sanctions_entities + matching στα
    market_companies (ΣΥΝΥΠΑΡΧΕΙ με το FISMA daily job — άλλο id/ροή!)."""
    from backend.core.sanctions.engine import refresh_market_sanctions

    try:
        stats = await _record_scheduler_run(
            "market_sanctions_refresh",
            {},
            refresh_market_sanctions,
            max_interval_minutes=10080,
        )
        logger.info(
            "scheduler: market sanctions entries={} hits={}",
            stats.get("entries"), stats.get("hits"),
        )
    except Exception as e:
        logger.exception("scheduler: market sanctions failed: {}", e)


async def _job_insights_digest() -> None:
    try:
        stats = await _record_scheduler_run(
            "insights_digest",
            {},
            sweep_insights_digests,
            max_interval_minutes=1440,  # καθημερινό job
        )
        if stats.get("delivered") or stats.get("failures"):
            logger.info(
                "scheduler: insights digests delivered={} failures={}",
                stats.get("delivered"),
                stats.get("failures"),
            )
    except Exception as e:
        logger.exception("scheduler: insights digest failed: {}", e)


async def _job_kimdis_opendata() -> None:
    from backend.core.crawler.kimdis_sync import sync_recent

    try:
        stats = await _record_scheduler_run(
            "kimdis_opendata",
            {},
            sync_recent,
            max_interval_minutes=1440,  # ημερήσιο incremental
        )
        logger.info(
            "scheduler: kimdis opendata sync contract={} payment={} auction={}",
            stats.get("contract"), stats.get("payment"), stats.get("auction"),
        )
    except Exception as e:
        logger.exception("scheduler: kimdis opendata sync failed: {}", e)


async def _job_kimdis_notices_active() -> None:
    """Ενεργές προκηρύξεις (ΕΣΗΔΗΣ κλπ) — η κάλυψη των ανοιχτών διαγωνισμών."""
    from backend.core.crawler.kimdis_sync import sync_active_notices

    try:
        stats = await _record_scheduler_run(
            "kimdis_notices_active",
            {},
            sync_active_notices,
            max_interval_minutes=480,  # κάθε 6 ώρες
        )
        logger.info(
            "scheduler: kimdis active notices fetched={} inserted={} updated={}",
            stats.get("fetched"), stats.get("inserted"), stats.get("updated"),
        )
    except Exception as e:
        logger.exception("scheduler: kimdis active notices sync failed: {}", e)


async def _job_knowledge_recovery() -> None:
    """Επανεκκίνηση κολλημένων knowledge εγγράφων (background task έπεσε)."""
    from backend.core.product_knowledge.service import resume_stuck_knowledge_documents

    try:
        n = await resume_stuck_knowledge_documents(stale_minutes=15)
        if n:
            logger.warning(
                "scheduler: επανεκκίνηση {} κολλημένων knowledge εγγράφων", n
            )
    except Exception as e:
        logger.exception("scheduler: knowledge recovery failed: {}", e)


async def _job_ingestion_recovery() -> None:
    """Επανεκκίνηση κολλημένων ingestion sessions (normalizing/extracting).

    Χωρίς αυτό, ένα exception στη μέση της επεξεργασίας αφήνει το session
    «normalizing» για πάντα (το resume στο startup τρέχει ΜΟΝΟ σε restart).
    """
    from backend.core.ingestion.service import resume_stuck_sessions

    try:
        n = await resume_stuck_sessions()
        if n:
            logger.warning(
                "scheduler: επανεκκίνηση {} κολλημένων ingestion sessions", n
            )
    except Exception as e:
        logger.exception("scheduler: ingestion recovery failed: {}", e)


async def _job_agent_deadline_sweep() -> None:
    """Πράκτορας πελάτη: ντετερμινιστικός trigger «deadline 1-7 μέρες»."""
    from backend.core.agent import agent_events

    try:
        await agent_events.ensure_indexes()
        n = await agent_events.sweep_deadline_triggers()
        if n:
            logger.info("scheduler: agent deadline sweep created {} events", n)
    except Exception as e:
        logger.exception("scheduler: agent deadline sweep failed: {}", e)


async def _job_market_pulse() -> None:
    """Πράκτορας πελάτη: καθημερινό «Παλμός Αγοράς» brief για κάθε χρήστη."""
    from backend.core.agent import market_pulse

    try:
        stats = await _record_scheduler_run(
            "market_pulse",
            {},
            market_pulse.sweep_market_pulse,
            exclusive=False,
            max_interval_minutes=1440,
        )
        logger.info("scheduler: market pulse {}", stats)
    except Exception as e:
        logger.exception("scheduler: market pulse failed: {}", e)


async def _job_monthly_brief() -> None:
    """Πράκτορας πελάτη: μηνιαία προσωποποιημένη ενημέρωση (1η του μήνα)."""
    from backend.core.agent import monthly_brief

    try:
        stats = await _record_scheduler_run(
            "monthly_brief",
            {},
            monthly_brief.sweep_monthly_briefs,
            exclusive=False,
            max_interval_minutes=44640,  # 31 μέρες
        )
        logger.info("scheduler: monthly briefs {}", stats)
    except Exception as e:
        logger.exception("scheduler: monthly briefs failed: {}", e)


async def _job_funding_calls() -> None:
    """Προσκλήσεις χρηματοδότησης ΕΣΠΑ / Ελλάδα 2.0 — ημερήσιο sweep (Διαύγεια)."""
    from backend.core.crawler.funding_calls import sweep_funding_calls

    try:
        stats = await _record_scheduler_run(
            "funding_calls",
            {},
            sweep_funding_calls,
            exclusive=False,
            max_interval_minutes=1440,
        )
        logger.info("scheduler: funding calls {}", stats)
    except Exception as e:
        logger.exception("scheduler: funding calls failed: {}", e)


async def _job_fundsense_ingest() -> None:
    """FundSense F8a — EU F&T + ΕΛΙΔΕΚ → fs_opportunities (additive)."""
    from backend.core.fundsense.sources.runner import ingest_all

    try:
        stats = await _record_scheduler_run(
            "fundsense_ingest",
            {"max_pages": 4},
            ingest_all,
            exclusive=False,
            max_interval_minutes=max(
                360, get_settings().fundsense_ingest_interval_hours * 120),
        )
        logger.info("scheduler: fundsense ingest {}", stats)
        try:
            from backend.core.fundsense.semantic import reindex
            from backend.db.mongo import get_db

            sem = await reindex(get_db())
            logger.info("scheduler: fundsense semantic reindex {}", sem)
        except Exception as e:  # noqa: BLE001 — ποτέ δεν σπάει το ingest
            logger.warning("scheduler: fundsense semantic reindex failed: {}", e)
    except Exception as e:
        logger.exception("scheduler: fundsense ingest failed: {}", e)


async def _job_spikes_prewarm() -> None:
    """📈 Pre-warm το shared spike cache — οι χρήστες ΠΟΤΕ δεν βλέπουν cold scan!"""
    from backend.core.investsense.spikes import detect_spikes
    from backend.db.mongo import get_db

    try:
        out = await detect_spikes(get_db())
        logger.info("scheduler: spikes prewarm ({} όροι!)",
                    len(out.get("spikes") or []))
    except Exception as e:  # noqa: BLE001
        logger.warning("scheduler: spikes prewarm failed: {}", e)


async def _job_cyber_watchtower() -> None:
    """🛡️ Cyber Watchtower — OTX pulses → signals (GR relevance flag!)."""
    from backend.core.investsense.cyber import ingest_cyber
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "cyber_watchtower", {}, lambda: ingest_cyber(get_db()),
            exclusive=False, max_interval_minutes=360)
        logger.info("scheduler: cyber watchtower {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: cyber watchtower failed: {}", e)


async def _job_telegram_sense() -> None:
    """📱 Telegram Sense — δημόσια κανάλια → signals (t.me/s, χωρίς credentials!)."""
    from backend.core.investsense.telegram_sense import ingest_telegram_sense
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "telegram_sense", {}, lambda: ingest_telegram_sense(get_db()),
            exclusive=False, max_interval_minutes=180)
        logger.info("scheduler: telegram sense {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: telegram sense failed: {}", e)


async def _job_market_prices() -> None:
    """📈 ΧΑΑ daily closes (18:10 μετά το κλείσιμο!) — 1 batch request/ημέρα."""
    from backend.core.market.prices import sync_daily_prices
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "market_prices", {}, lambda: sync_daily_prices(get_db()),
            exclusive=True, max_interval_minutes=1440)
        logger.info("scheduler: market prices quotes={} failed={}",
                    stats.get("quotes"), len(stats.get("failed") or []))
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: market prices failed: {}", e)


async def _job_eurostat_sync() -> None:
    """📊 Eurostat macro series — weekly, deterministic, no LLM."""
    from backend.core.macro.eurostat import sync_all
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "eurostat_sync", {}, lambda: sync_all(get_db()),
            exclusive=True, max_interval_minutes=24 * 60)
        logger.info("scheduler: eurostat {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: eurostat failed: {}", e)


async def _job_euro2day() -> None:
    """📰 Euro2day RSS → signals (τα spikes/themes το βλέπουν ΑΥΤΟΜΑΤΑ!)."""
    from backend.core.investsense.euro2day import ingest_euro2day
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "euro2day", {}, lambda: ingest_euro2day(get_db()),
            exclusive=False, max_interval_minutes=120)
        logger.info(
            "scheduler: euro2day feeds={} new={} errors={}",
            stats.get("feeds"), stats.get("inserted"),
            len(stats.get("errors") or []))
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: euro2day failed: {}", e)

async def _job_early_warnings() -> None:
    """📌 Early warnings (events χωρίς κίνηση τιμής) + predictions (18:30)."""
    from backend.core.market.early_warning import sweep_early_warnings
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "early_warnings", {}, lambda: sweep_early_warnings(get_db()),
            exclusive=True, max_interval_minutes=1440)
        logger.info("scheduler: early warnings {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: early warnings failed: {}", e)


async def _job_xaa_announcements() -> None:
    """🏛 Ανακοινώσεις ΧΑ (Euronext — chromium, anti-bot!) → signals (30')."""
    from backend.core.investsense.xaa_announcements import (
        ingest_xaa_announcements,
    )
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "xa_announcements", {},
            lambda: ingest_xaa_announcements(get_db()),
            exclusive=True, max_interval_minutes=120)
        logger.info("scheduler: xa announcements items={} new={}",
                    stats.get("items"), stats.get("inserted"))
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: xa announcements failed: {}", e)


async def _job_resolve_move_predictions() -> None:
    """🎯 Brier resolve market predictions (10ημ horizon — 18:40)."""
    from backend.core.market.early_warning import resolve_move_predictions
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "move_predictions_resolve", {},
            lambda: resolve_move_predictions(get_db()),
            exclusive=True, max_interval_minutes=1440)
        logger.info("scheduler: move predictions {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: move predictions failed: {}", e)


async def _job_market_brief() -> None:
    """🧠 LLM σύνοψη ημέρας (explained moves) — 18:50."""
    from backend.core.market.explained import market_brief
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "market_brief", {}, lambda: market_brief(get_db(), force=True),
            exclusive=True, max_interval_minutes=1440)
        logger.info("scheduler: market brief available={} movers={}",
                    stats.get("available"), len(stats.get("movers") or []))
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: market brief failed: {}", e)


async def _job_financials_backfill() -> None:
    """📊 Financials backfill — ΟΛΟΣ ο γράφος, 20/run ανά 30' (incremental!)."""
    from backend.core.investsense.financials_backfill import backfill_batch
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "financials_backfill", {}, lambda: backfill_batch(get_db()),
            exclusive=True, max_interval_minutes=60, timeout_sec=1800)
        logger.info("scheduler: financials backfill {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: financials backfill failed: {}", e)


async def _job_graph_outcomes() -> None:
    """Resolve unified-graph feedback + preview predictions (daily)."""
    from backend.core.graph.outcomes import (
        ledger_readiness, readiness, resolve, resolve_ledger)
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "graph_outcomes", {}, lambda: resolve(get_db()),
            exclusive=False, max_interval_minutes=1440)
        ledger = await resolve_ledger(get_db())
        ready = await readiness(get_db())
        ledger_ready = await ledger_readiness(get_db())
        logger.info("scheduler: graph outcomes {} ledger={} feedback={}/{} ledger={}/{}",
                    stats, ledger, ready.get("resolved"), ready.get("needed"),
                    ledger_ready.get("resolved"), ledger_ready.get("needed"))
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: graph outcomes failed: {}", e)


async def _job_graph_model_health() -> None:
    """Weekly internal model-health/readiness report."""
    from backend.core.graph.health import build_health_report
    from backend.db.mongo import get_db

    try:
        report = await _record_scheduler_run(
            "graph_model_health", {},
            lambda: build_health_report(get_db(), persist=True),
            exclusive=False, max_interval_minutes=10080)
        logger.info("scheduler: graph model health status={} alerts={}",
                    report.get("status"), report.get("alerts"))
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: graph model health failed: {}", e)


async def _job_risk_resolve() -> None:
    """🎲 Bayesian predictions — resolve ληγμένων + Brier scores (daily)."""
    from backend.core.investsense.risk_bayes import resolve_due_predictions
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "risk_resolve", {}, lambda: resolve_due_predictions(get_db()),
            exclusive=False, max_interval_minutes=1440)
        logger.info("scheduler: risk resolve {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: risk resolve failed: {}", e)


async def _job_watchtower() -> None:
    """🌍 Watchtower — refresh εξωτερικών γεγονότων (USGS/NASA/GDACS/FIRMS).

    Deterministic, ΜΗΔΕΝ LLM — φθηνό. Exposure matching στα δικά μας data.
    """
    from backend.core.investsense.perception import refresh
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "watchtower_refresh", {}, lambda: refresh(get_db()),
            exclusive=False, max_interval_minutes=240)
        logger.info("scheduler: watchtower {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: watchtower failed: {}", e)


async def _job_intel_outcomes() -> None:
    """Reconcile Intel Brief outcomes with participants/contracts (daily)."""
    from backend.core.investsense.intel_brief import reconcile_outcomes
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "intel_outcomes", {}, lambda: reconcile_outcomes(get_db()),
            exclusive=False, max_interval_minutes=1440)
        logger.info("scheduler: intel outcomes {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: intel outcomes failed: {}", e)


async def _job_gdelt_events() -> None:
    """GDELT 2.0 Events — latest 15-minute export, Greek relevance + links."""
    from backend.core.investsense.gdelt_events import ingest_latest
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "gdelt_events", {}, lambda: ingest_latest(get_db()),
            exclusive=False, max_interval_minutes=60)
        logger.info("scheduler: gdelt events {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: gdelt events failed: {}", e)


async def _job_gdelt_gkg() -> None:
    """GDELT 2.0 GKG ? themes/orgs/locations for cross-domain context."""
    from backend.core.investsense.gdelt_gkg import ingest_latest
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "gdelt_gkg", {}, lambda: ingest_latest(get_db()),
            exclusive=False, max_interval_minutes=60)
        logger.info("scheduler: gdelt gkg {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: gdelt gkg failed: {}", e)


async def _job_surety_opportunities() -> None:
    """RiskOS — rebuild surety opportunities από πρόσφατες αναθέσεις (12h).

    Χωρίς αυτό, το Briefing Room κρατούσε για ΠΑΝΤΑ τις 3 μεγαλύτερες
    εγγυήσεις (sort guarantee_eur) — το collection δεν ανανεωνόταν.
    """
    from backend.core.investsense.surety import build_surety_opportunities
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "surety_opportunities", {},
            lambda: build_surety_opportunities(get_db()),
            exclusive=False, max_interval_minutes=720)
        logger.info("scheduler: surety opportunities {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: surety opportunities failed: {}", e)


async def _job_investsense_ingest() -> None:
    """InvestSense Phase 1 — early signals από τις πηγές (additive, ανά 12h)."""
    from backend.core.investsense.sources.runner import ingest_all

    try:
        stats = await _record_scheduler_run(
            "investsense_ingest",
            {},
            ingest_all,
            exclusive=False,
            max_interval_minutes=max(
                360, get_settings().investsense_ingest_interval_hours * 120),
        )
        logger.info("scheduler: investsense ingest {}", stats.get("totals"))
        # Canonical project linking στα νέα/unlinked signals — retry κάθε 12h
        # (όταν ένα early signal αποκτήσει project στο graph, συνδέεται).
        try:
            from backend.core.investsense.linking import backfill_links
            from backend.db.mongo import get_db

            link_stats = await backfill_links(get_db())
            logger.info("scheduler: investsense links {}", link_stats)
        except Exception as e:  # noqa: BLE001 — ποτέ δεν σπάει το ingest
            logger.warning("scheduler: investsense links failed: {}", e)
    except Exception as e:
        logger.exception("scheduler: investsense ingest failed: {}", e)


async def _job_sanctions_refresh() -> None:
    """FISMA sanctions list — daily refresh (Big 5 AML compliance)."""
    from backend.core.investsense.sanctions import refresh
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "sanctions_refresh", {}, lambda: refresh(get_db()),
            exclusive=False, max_interval_minutes=26 * 60)
        logger.info("scheduler: sanctions refresh {}", stats)
    except Exception as e:
        logger.exception("scheduler: sanctions refresh failed: {}", e)


async def _job_fundsense_deadlines() -> None:
    """FundSense — ειδοποιήσεις προθεσμιών (14/7/3 ημέρες) ανά προφίλ."""
    from backend.core.fundsense.notify import sweep
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "fundsense_deadlines", {}, lambda: sweep(get_db()),
            exclusive=False, max_interval_minutes=1440)
        logger.info("scheduler: fundsense deadlines {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: fundsense deadlines failed: {}", e)


async def _job_ml_retrain() -> None:
    """🤖 Weekly retrain του discount ML (τα ΚΗΜΔΗΣ μεγαλώνουν καθημερινά)."""
    from backend.core.ml.discount import train_and_store
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "ml_retrain", {}, lambda: train_and_store(get_db()),
            exclusive=False, max_interval_minutes=7 * 24 * 60)
        logger.info("scheduler: ml retrain v{} MAE={} cov={}",
                    stats.get("version"), stats.get("mae_p50"),
                    stats.get("coverage_p25_p75_pct"))
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: ml retrain failed: {}", e)


async def _job_pending_drain() -> None:
    from backend.config import get_settings

    """Φάση 2 της ροής crawl→queue→match: ξεφορτώνει την ουρά με budget.

    Ο scheduler αφαιρεί αυτό το job όταν ``matcher_worker_enabled=true``·
    το matcher worker καλεί την ίδια function απευθείας.

    Κάθε run επεξεργάζεται έως crawler_drain_budget_sec και σταματά σε όριο
    slice — restart-safe (checkpoint ανά 25άδα)· τα υπόλοιπα τα παίρνει το
    επόμενο run. Έτσι τα crawls κλείνουν σε λεπτά, τα matches out-of-band."""
    from backend.core.crawler.pending_queue import drain_pending

    try:
        stats = await _record_scheduler_run(
            "pending_drain",
            {},
            lambda: drain_pending(
                deadline_sec=get_settings().crawler_drain_budget_sec,
                lease_key="crawler_pending"),
            exclusive=False,
            max_interval_minutes=30,
        )
        if stats.get("processed"):
            logger.info(
                "scheduler: pending drain processed={} matched={} remaining={}",
                stats.get("processed"), stats.get("matches_persisted"),
                stats.get("remaining"))
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: pending drain failed: {}", e)


async def _job_tender_lifecycle() -> None:
    """Καθημερινός lifecycle reconciler: κλείνει ληγμένα tenders/ευκαιρίες,
    αρχειοθετεί παλιά matches — ώστε ΚΑΝΕΙΣ πελάτης να μη βλέπει ξανά
    ληγμένα ως ενεργά (16.665 βρέθηκαν «active» με περασμένη προθεσμία)."""
    from backend.core.crawler.lifecycle import reconcile_lifecycle
    from backend.db.mongo import get_db

    try:
        stats = await _record_scheduler_run(
            "tender_lifecycle", {}, lambda: reconcile_lifecycle(get_db()),
            exclusive=False, max_interval_minutes=1440)
        logger.info("scheduler: tender lifecycle {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: tender lifecycle failed: {}", e)


async def _job_ted_notices() -> None:
    """TED Europa — ICT προκηρύξεις άνω των ορίων (ημερήσιο)."""
    from backend.core.crawler.ted_crawler import sweep_ted_notices

    try:
        stats = await _record_scheduler_run(
            "ted_notices",
            {},
            sweep_ted_notices,
            exclusive=False,
            max_interval_minutes=1440,
        )
        logger.info("scheduler: ted notices {}", stats)
    except Exception as e:
        logger.exception("scheduler: ted notices failed: {}", e)

    # Lead-time dataset ζεστό μετά το sweep (cache 6h στο compute_ted_lead_time)
    try:
        from backend.core.crawler.ted_lead_time import compute_ted_lead_time

        lt = await compute_ted_lead_time()
        logger.info("scheduler: ted lead-time {}", lt)
    except Exception as e:
        logger.exception("scheduler: ted lead-time failed: {}", e)


async def _job_ted_graph_enrich() -> None:
    """Bounded TED XML buyer enrichment + fuzzy review candidates."""
    from backend.core.investsense.ted_graph import (
        enrich_pending_notices,
        enqueue_tender_candidates,
    )
    from backend.db.mongo import get_db

    try:
        db = get_db()
        enriched = await enrich_pending_notices(db, limit=20)
        fuzzy = await enqueue_tender_candidates(db, limit=10)
        logger.info("scheduler: ted graph enrich {} fuzzy {}", enriched, fuzzy)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: ted graph enrich failed: {}", e)


async def _job_chain_edges_backfill() -> None:
    """Bounded materialized chain backfill for active tenders."""
    from backend.core.investsense.chain_edges import build_chain_edges
    from backend.db.mongo import get_db

    try:
        async with _CHAIN_BUILD_LOCK:
            stats = await _record_scheduler_run(
                "chain_edges_backfill",
                {"limit": 50, "active_only": True},
                lambda: build_chain_edges(
                    get_db(), limit=50, dry_run=False, active_only=True),
                exclusive=False,
                max_interval_minutes=20,
            )
        logger.info("scheduler: chain edges backfill {}", stats)
    except Exception as exc:  # noqa: BLE001
        logger.exception("scheduler: chain edges backfill failed: {}", exc)


async def _job_chain_edges_historical() -> None:
    """Bounded raw historical chain backfill with its own cursor."""
    from backend.core.investsense.chain_edges import (
        build_historical_chain_edges,
    )

    settings = get_settings()
    batch = max(1, min(500, int(getattr(
        settings, "chain_edges_historical_batch", 200))))
    try:
        async with _CHAIN_BUILD_LOCK:
            stats = await _record_scheduler_run(
                "chain_edges_historical",
                {"limit": batch},
                lambda: build_historical_chain_edges(
                    get_db(), limit=batch, dry_run=False),
                exclusive=False,
                max_interval_minutes=60,
            )
        logger.info("scheduler: chain edges historical {}", stats)
    except Exception as exc:  # noqa: BLE001
        logger.exception("scheduler: chain edges historical failed: {}", exc)


async def _job_pre_tender_signals() -> None:
    """Pre-tender σήματα Διαύγειας (σκοπιμότητα/ανάληψη/προγραμματική) — ημερήσιο."""
    from backend.core.crawler.pre_tender_signals import sweep_pre_tender_signals

    try:
        stats = await _record_scheduler_run(
            "pre_tender_signals",
            {},
            sweep_pre_tender_signals,
            exclusive=False,
            max_interval_minutes=1440,
        )
        logger.info("scheduler: pre-tender signals {}", stats)
    except Exception as e:
        logger.exception("scheduler: pre-tender signals failed: {}", e)


async def _job_deliberations() -> None:
    """Διαβουλεύσεις ΕΣΗΔΗΣ (RSS) — ημερήσιο."""
    from backend.core.crawler.deliberations import sweep_deliberations

    try:
        stats = await _record_scheduler_run(
            "deliberations",
            {},
            sweep_deliberations,
            exclusive=False,
            max_interval_minutes=1440,
        )
        logger.info("scheduler: deliberations {}", stats)
    except Exception as e:
        logger.exception("scheduler: deliberations failed: {}", e)


async def _job_site_watch() -> None:
    """Sites φορέων — έλεγχος νέων αναρτήσεων (ημερήσιο)."""
    from backend.core.crawler.site_watch import sweep_site_watch

    try:
        stats = await _record_scheduler_run(
            "site_watch",
            {},
            sweep_site_watch,
            exclusive=False,
            max_interval_minutes=1440,
        )
        logger.info("scheduler: site watch {}", stats)
    except Exception as e:
        logger.exception("scheduler: site watch failed: {}", e)


async def _job_identifiers() -> None:
    """Γ0+Γ1 — εξαγωγέας θεσμικών αναγνωριστών (ημερήσιο, incremental).

    1. backfill_diavgeia_texts: κείμενο σε funding/signals χωρίς enriched_text
       (Πέρασμα Α text-layer, Πέρασμα Β OCR μόνο αν κενό, max 8 σελίδες)
    2. sweep_identifiers: ό,τι νέο εμφανίστηκε περνά από τον regex εξαγωγέα
    """
    from backend.core.crawler.identifiers import (
        backfill_diavgeia_texts,
        sweep_identifiers,
    )

    try:
        stats = await _record_scheduler_run(
            "identifiers_g0",
            {},
            backfill_diavgeia_texts,
            exclusive=False,
            max_interval_minutes=1440,
        )
        logger.info("scheduler: G1 diavgeia texts {}", stats)
    except Exception as e:
        logger.exception("scheduler: G1 diavgeia texts failed: {}", e)
    try:
        stats = await _record_scheduler_run(
            "identifiers_g0",
            {},
            sweep_identifiers,
            exclusive=False,
            max_interval_minutes=1440,
        )
        logger.info("scheduler: G0 identifiers {}", stats)
    except Exception as e:
        logger.exception("scheduler: G0 identifiers failed: {}", e)

    # Γ1: ξαναχτίζει τον γράφο έργου μετά από κάθε νέο κύμα αναγνωριστών
    try:
        from backend.core.agent.project_graph import build_projects_from_identifiers

        stats = await build_projects_from_identifiers()
        logger.info("scheduler: G1 project graph {}", stats)
    except Exception as e:
        logger.exception("scheduler: G1 project graph failed: {}", e)

    # Γ2: πιθανοτικός resolver για έγγραφα χωρίς κωδικό (auto-link + review queue)
    try:
        from backend.core.agent.project_graph import link_uncoded_documents

        stats = await link_uncoded_documents()
        logger.info("scheduler: G2 uncoded links {}", stats)
    except Exception as e:
        logger.exception("scheduler: G2 uncoded links failed: {}", e)

    # Γ3: πίνακας μεταβάσεων από τα stage_history
    try:
        from backend.core.agent.transitions import build_transitions

        stats = await build_transitions()
        logger.info("scheduler: G3 transitions {}", stats)
    except Exception as e:
        logger.exception("scheduler: G3 transitions failed: {}", e)

    # Future Tender Twins: αναγέννηση ενεργών + επίλυση ωριμασμένων
    try:
        from backend.core.agent.future_twin.service import refresh_all_twins

        stats = await refresh_all_twins()
        logger.info("scheduler: future twins {}", stats)
    except Exception as e:
        logger.exception("scheduler: future twins failed: {}", e)
    try:
        from backend.core.agent.future_twin.resolution import resolve_matured_twins

        stats = await resolve_matured_twins()
        logger.info("scheduler: twin resolutions {}", stats)
    except Exception as e:
        logger.exception("scheduler: twin resolutions failed: {}", e)


async def _job_hypotheses() -> None:
    """Πράκτορας πελάτη: hypothesis engine (ΜΟΝΟ όταν υπάρχει ισχυρό σήμα)."""
    from backend.core.agent import predictions

    try:
        await predictions.ensure_indexes()
        stats = await predictions.sweep_hypotheses()
        logger.info("scheduler: hypotheses {}", stats)
    except Exception as e:
        logger.exception("scheduler: hypotheses failed: {}", e)


async def _job_resolve_predictions() -> None:
    """Νυχτερινό: επίλυση ώριμων υποθέσεων + Brier score."""
    from backend.core.agent import predictions

    try:
        await predictions.ensure_indexes()
        n = await predictions.resolve_matured()
        if n:
            logger.info("scheduler: resolved {} predictions", n)
    except Exception as e:
        logger.exception("scheduler: predictions resolution failed: {}", e)


async def _job_bi_compute() -> None:
    from backend.core.bi import sweep_bi_compute

    try:
        stats = await _record_scheduler_run(
            "bi_compute",
            {},
            sweep_bi_compute,
            max_interval_minutes=1440,  # ημερήσιο recompute
        )
        logger.info(
            "scheduler: BI compute expiries={} benchmarks={} share={} competitors={}",
            stats.get("expiries"), stats.get("benchmarks"),
            stats.get("market_share"), stats.get("competitors"),
        )
    except Exception as e:
        logger.exception("scheduler: BI compute failed: {}", e)


async def _job_entity_resolution() -> None:
    from backend.core.bi.entity_resolution import sweep_entity_resolution

    try:
        stats = await _record_scheduler_run(
            "entity_resolution",
            {},
            lambda: sweep_entity_resolution(limit=60, budget_sec=600),
            max_interval_minutes=1440,  # ημερήσιο
        )
        logger.info(
            "scheduler: entity resolution candidates={} resolved={} not_found={}",
            stats.get("candidates"), stats.get("resolved"), stats.get("not_found"),
        )
    except Exception as e:
        logger.exception("scheduler: entity resolution failed: {}", e)


async def _run_boot_interval_catchup(sch: AsyncIOScheduler) -> None:
    """Stale-aware interval catch-up after boot (does not block startup).

    Recent sources are left alone. A job whose last success is older than
    1.25x its interval is scheduled once; this prevents skipped daily jobs
    (bi_compute/entity_resolution) from never running across restarts.
    """
    await asyncio.sleep(5)
    from datetime import timedelta as _td

    db = get_db()
    now = datetime.now(timezone.utc)
    first = {"diavgeia_active", "kimdis_active", "eshdis_active"}
    hard_skip = {"graph_cycle", "tender_graph", "darkweb_cycle"}
    source_map = {
        "isupplies_active": "isupplies",
        "isupplies_completed": "isupplies",
        "diavgeia_active": "diavgeia",
        "kimdis_active": "kimdis",
        "eshdis_active": "eshdis",
        "euro2day_ingest": "euro2day",
        "xa_announcements_ingest": "xa_announcements",
        "market_prices_daily": "market_prices",
        "market_brief_daily": "market_brief",
        "insights_digest": "insights_digest",
    }
    caught = 0
    for idx, job in enumerate(sorted(sch.get_jobs(), key=lambda j: j.id)):
        if not isinstance(job.trigger, IntervalTrigger):
            continue
        jid = job.id
        if jid in first:
            target = now + _td(seconds=10 + (idx % 3) * 8)
        elif jid in hard_skip:
            continue
        elif job.trigger.interval < _td(hours=2):
            continue
        else:
            source = source_map.get(jid, jid)
            last = await db["crawler_runs"].find_one(
                {"source": source, "status": "succeeded"},
                sort=[("started_at", -1)])
            last_at = (last or {}).get("started_at")
            if last_at is not None:
                if last_at.tzinfo is None:
                    last_at = last_at.replace(tzinfo=timezone.utc)
                if now - last_at < job.trigger.interval * 1.25:
                    continue
            target = now + _td(seconds=60 + (idx % 20) * 45)
        try:
            job.modify(next_run_time=target)
            caught += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("boot interval catch-up skip {}: {}", jid, exc)
    if caught:
        logger.info("scheduler: stale-aware catch-up scheduled {} jobs", caught)


async def _job_boot_cron_catchup() -> None:
    """📅 Daily Cron catch-up — restart στην ώρα του job = χάθηκε (χωρίς
    persistent jobstore). Αν το τελευταίο succeeded run είναι >23h ΚΑΙ το
    επόμενο είναι >6h μακριά, τρέξε το τώρα (stagger). Τρέχει ωριαία."""
    from datetime import timedelta

    sch = _scheduler
    if sch is None:
        return
    db = get_db()
    now = datetime.now(timezone.utc)
    idx = 0
    for job in sorted(sch.get_jobs(), key=lambda j: j.id):
        if not isinstance(job.trigger, CronTrigger):
            continue
        nrt = getattr(job, "next_run_time", None)
        if nrt is None:
            continue
        if nrt.tzinfo is None:
            nrt = nrt.replace(tzinfo=timezone.utc)
        if nrt <= now + timedelta(hours=6):
            continue
        last = await db["crawler_runs"].find_one(
            {"source": job.id, "status": "succeeded"},
            sort=[("started_at", -1)])
        st = (last or {}).get("started_at")
        if st is None:
            continue
        if st.tzinfo is None:
            st = st.replace(tzinfo=timezone.utc)
        age_h = (now - st).total_seconds() / 3600
        if age_h > 23:
            try:
                job.modify(
                    next_run_time=now + timedelta(seconds=20 + idx * 10))
                idx += 1
                logger.info("cron catch-up: {} (last {:.1f}h) → τώρα",
                            job.id, age_h)
            except Exception as exc:  # noqa: BLE001
                logger.warning("cron catch-up skip {}: {}", job.id, exc)


async def mark_stale_runs_interrupted(cutoff_minutes: int = 45) -> None:
    """Στην εκκίνηση: όσα runs άφησε «RUNNING» ο προηγούμενος (σκοτωμένος)
    process σημαίνονται «interrupted» (ΟΧΙ failed — δεν είναι αποτυχία πηγής,
    είναι δικό μας restart/deploy!) ώστε να μη στοιχειώνουν το health/alert.
    Μόνο runs που δεν έχουν ενημερωθεί πρόσφατα (cutoff), ώστε τα live runs
    της άλλης υπηρεσίας να μην πατιούνται."""
    from datetime import datetime, timedelta, timezone

    try:
        from backend.db.mongo import get_db

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=max(10, int(cutoff_minutes)))
        res = await get_db()["crawler_runs"].update_many(
            {"status": "running", "updated_at": {"$lte": cutoff}},
            {"$set": {"status": "interrupted", "finished_at": now,
                      "completed_at": now, "updated_at": now,
                      "error": "interrupted by restart"}},
        )
        if res.modified_count:
            logger.info("scheduler: marked {} stale RUNNING runs as interrupted",
                        res.modified_count)
    except Exception as exc:  # noqa: BLE001
        logger.warning("scheduler: stale-run janitor failed: {}", exc)


async def _job_stale_runs_janitor() -> None:
    """Περιοδικό καθάρισμα «running» runs που κόπηκαν εν κινήσει.

    Χωρίς αυτό, ένα run που κόπηκε από restart/OOM μένει «running» για
    πάντα → το health το θεωρεί ενεργό και ΔΕΝ στέλνει stale alert.
    Cutoff 60' = μεγαλύτερο από κάθε heavy timeout (25'), άρα δεν πατάει
    ζωντανά runs.
    """
    try:
        await mark_stale_runs_interrupted(cutoff_minutes=60)
        from backend.core.jobs.runs import mark_stale_runs

        n = await mark_stale_runs(cutoff_minutes=120)
        if n:
            logger.warning(
                "scheduler: marked {} stale job_runs as interrupted", n)
    except Exception as exc:  # noqa: BLE001
        logger.warning("scheduler: stale-runs janitor failed: {}", exc)


async def _job_darkweb_cycle() -> None:
    """Dark Wing — CLEARNET OSINT (XDART-Φ port): collect → triage → synthesis.

    ISOLATED: dirty pool + ξεχωριστές collections — ΠΟΤΕ ανάμειξη με verified.
    Fail-closed: τρέχει ΜΟΝΟ με darkweb_enabled=True (guard ΚΑΙ εδώ ΚΑΙ στο
    runtime — defence-in-depth!).
    """
    settings = get_settings()
    if not getattr(settings, "darkweb_enabled", False):
        return  # fail-closed — disabled by default
    try:
        from backend.core.investsense.darkweb_runtime import run_darkweb_cycle

        stats = await run_darkweb_cycle()
        logger.info("darkweb-cycle: {}", stats)
    except Exception as exc:  # noqa: BLE001 — ποτέ δεν ρίχνει τον scheduler!
        logger.warning("darkweb-cycle failed: {}", exc)


async def _job_kalchas_proactive() -> None:
    """🤖 Κάλχας Proactive — deterministic scan κάθε 30' (μηδέν LLM εδώ!).

    Για ενεργούς χρήστες: νέα matches + dark alerts → digest + badge.
    """
    try:
        from backend.core.agent.proactive import run_proactive_cycle

        stats = await run_proactive_cycle()
        if stats.get("digests"):
            logger.info("kalchas-proactive: {}", stats)
    except Exception as exc:  # noqa: BLE001 — ποτέ δεν ρίχνει τον scheduler!
        logger.warning("kalchas-proactive failed: {}", exc)


async def _job_tender_graph() -> None:
    """CPV-aware demand-side graph: tenders + companies + similar."""
    from backend.core.market_graph.tender_graph import refresh_tender_graph

    try:
        stats = await refresh_tender_graph()
        logger.info("scheduler: tender graph {}", stats)
    except Exception as e:  # noqa: BLE001
        logger.exception("scheduler: tender graph failed: {}", e)


def start_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    settings = get_settings()
    sch = AsyncIOScheduler(timezone="Europe/Athens")
    try:
        from backend.core.jobs import runs as job_runs

        job_runs.install(sch)
    except Exception as exc:  # noqa: BLE001
        logger.warning("scheduler: durable job_runs install failed: {}", exc)

    sch.add_job(
        _job_isupplies_active,
        IntervalTrigger(minutes=settings.crawler_active_interval_min),
        id="isupplies_active",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )
    sch.add_job(
        _job_isupplies_completed,
        IntervalTrigger(hours=settings.crawler_completed_interval_hours),
        id="isupplies_completed",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=600,
    )
    sch.add_job(
        _job_diavgeia_active,
        IntervalTrigger(minutes=settings.crawler_diavgeia_interval_min),
        id="diavgeia_active",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )
    sch.add_job(
        _job_kimdis_active,
        IntervalTrigger(minutes=settings.crawler_kimdis_interval_min),
        id="kimdis_active",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )
    sch.add_job(
        _job_eshdis_active,
        IntervalTrigger(minutes=settings.crawler_eshdis_interval_min),
        id="eshdis_active",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )
    sch.add_job(
        _job_enrich_details,
        # 10' (από 30'): το crawl ΔΕΝ κάνει inline enrichment πια — αυτό το
        # job γεμίζει τα thin tenders σε batches 40 ώστε το matching να έχει
        # πλήρες κείμενο χωρίς να μπλοκάρει τον κύκλο των crawlers.
        IntervalTrigger(minutes=10),
        id="enrich_details",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )
    if settings.match_outcomes_enabled:
        sch.add_job(
            _job_match_outcomes,
            IntervalTrigger(hours=settings.match_outcomes_interval_hours),
            id="match_outcomes",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
                    )
    if settings.participation_extract_enabled:
        sch.add_job(
            _job_participation_extract,
            IntervalTrigger(hours=settings.participation_extract_interval_hours),
            id="participation_extract",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
        )
    if settings.portfolio_snapshots_enabled:
        sch.add_job(
            _job_portfolio_snapshots,
            IntervalTrigger(hours=24),
            id="portfolio_snapshots",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )

    if settings.notifications_enabled:
        sch.add_job(
            _job_notifications,
            IntervalTrigger(minutes=settings.notifications_interval_min),
            id="notifications_sweep",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=120,
        )

    if settings.agents_auto_enabled:
        sch.add_job(
            _job_agents_auto,
            IntervalTrigger(minutes=settings.agents_auto_interval_min),
            id="agents_auto_runner",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
        )

    # ΓΡΑΦΟΣ + TWINS — κάθε 30 λεπτά: τα νέα έγγραφα γίνονται αναγνωριστές
    # → έργα → μεταβάσεις → twins χωρίς να περιμένουμε τον ημερήσιο κύκλο.
    sch.add_job(
        _job_graph_cycle,
        # Graph enrichment is CPU/IO-heavy; 30m caused scheduler event-loop
        # starvation when it coincided with crawler jobs. Run it 3-hourly.
        IntervalTrigger(minutes=180),
        id="graph_cycle",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )

    # Discovery: εβδομαδιαίο probe για νέα iSupplies subdomains
    sch.add_job(
        _job_isupplies_discovery,
        IntervalTrigger(hours=24 * 7),
        id="isupplies_discovery",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )

    # Dedup sweep: κάθε 6 ώρες ενοποιεί διπλο-καταχωρημένους διαγωνισμούς
    sch.add_job(
        _job_dedup_sweep,
        IntervalTrigger(hours=6),
        id="dedup_sweep",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=600,
    )

    # Scout: indexing pre-tender RAG κάθε 20' + κύκλος σάρωσης ανά χρήστη.
    if settings.scout_enabled:
        sch.add_job(
            _job_pre_tender_index,
            IntervalTrigger(minutes=20),
            id="pre_tender_index",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
        )
        sch.add_job(
            _job_scout,
            IntervalTrigger(minutes=max(30, settings.scout_interval_minutes)),
            id="scout",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
        )

    # Νυχτερινό Compliance Refresh — 04:30 Europe/Athens, όλοι οι πελάτες.
    if settings.compliance_refresh_enabled:
        sch.add_job(
            _job_compliance_refresh,
            CronTrigger(hour=max(0, min(23, settings.compliance_refresh_hour)),
                        minute=30, timezone="Europe/Athens"),
            id="compliance_refresh",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )

    if settings.priority_alerts_enabled:
        sch.add_job(
            _job_priority_alerts,
            IntervalTrigger(minutes=settings.priority_alerts_interval_min),
            id="priority_alerts",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
        )

    # Admin self-alerts: ενημερώνει τον operator όταν πηγή/job αποτυγχάνει
    sch.add_job(
        _job_admin_alerts,
        IntervalTrigger(minutes=settings.admin_alerts_interval_min),
        id="admin_alerts",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )

    # Deadline reminders: υπενθύμιση για interested matches κοντά στη λήξη
    sch.add_job(
        _job_deadline_reminders,
        IntervalTrigger(minutes=settings.deadline_reminders_interval_min),
        id="deadline_reminders",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )

    # Watchlist («Ακολουθώ»): κινήσεις watched φορέων/εταιρειών/CPV (light!)
    if settings.watchlist_enabled:
        sch.add_job(
            _job_watchlist_sweep,
            IntervalTrigger(minutes=settings.watchlist_sweep_interval_min),
            id="watchlist_sweep",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
        )

    if settings.insights_digest_enabled:
        # Daily proactive insights — 07:30 Europe/Athens
        sch.add_job(
            _job_insights_digest,
            CronTrigger(hour=7, minute=30, timezone="Europe/Athens"),
            id="insights_digest",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
        )

    if getattr(settings, "market_graph_refresh_enabled", False):
        # Εβδομαδιαίο rebuild του έξυπνου γράφου (ΚΗΜΔΗΣ → edges + ranks)
        sch.add_job(
            _job_market_graph_refresh,
            IntervalTrigger(days=max(1, int(getattr(
                settings, "market_graph_refresh_days", 7)))),
            id="market_graph_refresh",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
                    )

    if getattr(settings, "tender_graph_enabled", True):
        sch.add_job(
            _job_tender_graph,
            IntervalTrigger(hours=max(1, int(getattr(
                settings, "tender_graph_hours", 6)))),
            id="tender_graph",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
        )

    if getattr(settings, "market_graph_enrich_enabled", False):
        # Ωριαίο ΓΕΜΗ enrichment (throttled 7/min — batch από config)
        sch.add_job(
            _job_market_graph_enrich,
            IntervalTrigger(minutes=max(15, int(getattr(
                settings, "market_graph_enrich_interval_min", 60)))),
            id="market_graph_enrich",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
        )

    if getattr(settings, "sanctions_enabled", False):
        # Εβδομαδιαίο market-graph sanctions (UN+OFAC → matching εταιρειών).
        # ΑΛΛΟ id από το FISMA daily — ΠΟΤΕ διπλό sanctions_refresh!
        sch.add_job(
            _job_market_sanctions_refresh,
            IntervalTrigger(days=max(1, int(getattr(
                settings, "sanctions_refresh_days", 7)))),
            id="market_sanctions_refresh",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
                    )

    if getattr(settings, "portfolio_sentinel_enabled", False):
        # Εβδομαδιαίο Portfolio Sentinel (early-warning monitored εταιρειών)
        sch.add_job(
            _job_portfolio_sentinel,
            IntervalTrigger(days=max(1, int(getattr(
                settings, "portfolio_sentinel_days", 7)))),
            id="portfolio_sentinel",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
                    )

    # 🔔 Portfolio alerts — αλλαγές στο χαρτοφυλάκιο (6h)
    sch.add_job(
        _job_portfolio_alerts,
        IntervalTrigger(hours=6),
        id="portfolio_alerts",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )

    # Knowledge recovery — κάθε 15' (έγγραφα που κόλλησαν σε restart).
    # ΑΝΕΞΑΡΤΗΤΟ από kimdis_opendata_enabled — παλιά ήταν nested εκεί και
    # η απενεργοποίηση του setting σκότωνε σιωπηλά το recovery.
    sch.add_job(
        _job_knowledge_recovery,
        IntervalTrigger(minutes=15),
        id="knowledge_recovery",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=600,
    )
    # Ingestion sessions recovery — κάθε 15' (sessions που κόλλησαν)
    sch.add_job(
        _job_ingestion_recovery,
        IntervalTrigger(minutes=15),
        id="ingestion_recovery",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=600,
    )
    # Πράκτορας πελάτη: deadline triggers — κάθε 60'
    sch.add_job(
        _job_agent_deadline_sweep,
        IntervalTrigger(minutes=60),
        id="agent_deadline_sweep",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )
    # Πράκτορας πελάτη: Παλμός Αγοράς — καθημερινά 07:00 Αθήνα
    if settings.perception_enabled:
        sch.add_job(
            _job_market_pulse,
            CronTrigger(hour=7, minute=0),
            id="market_pulse",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        # Hypothesis engine — 09:30 (ελέγχει αν υπάρχει ισχυρό σήμα)
        sch.add_job(
            _job_hypotheses,
            CronTrigger(hour=9, minute=30),
            id="hypotheses",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        # Επίλυση προβλέψεων + Brier — καθημερινά 03:30
        sch.add_job(
            _job_resolve_predictions,
            CronTrigger(hour=3, minute=30),
            id="resolve_predictions",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        # Μηνιαία προσωποποιημένη ενημέρωση — 1η του μήνα 07:30
        sch.add_job(
            _job_monthly_brief,
            CronTrigger(day=1, hour=7, minute=30),
            id="monthly_brief",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=86400,
        )
        # Προσκλήσεις χρηματοδότησης ΕΣΠΑ/Ελλάδα 2.0 — καθημερινά 06:00
        sch.add_job(
            _job_funding_calls,
            CronTrigger(hour=6, minute=0),
            id="funding_calls",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200,
        )
        # FundSense sources (F8a) — ανά 6 ώρες, namespace fs_ (additive)
        if settings.fundsense_ingest_enabled:
            sch.add_job(
                _job_fundsense_ingest,
                IntervalTrigger(
                    hours=settings.fundsense_ingest_interval_hours),
                id="fundsense_ingest",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=1800,
            )
        # InvestSense sources (Phase 1) — early signals, ανά 12h (additive)
        if settings.investsense_ingest_enabled:
            sch.add_job(
                _job_investsense_ingest,
                IntervalTrigger(
                    hours=settings.investsense_ingest_interval_hours),
                id="investsense_ingest",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=1800,
                            )
        sch.add_job(
            _job_watchtower,
            IntervalTrigger(hours=2),
            id="watchtower_refresh",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            # CATCH-UP στο boot: χωρίς αυτό, κάθε restart (deploy!) σπρώχνει
            # το πρώτο run +2h → σε συχνά deploys το Watchtower (και το νέο
            # GDELT feed) δεν ανανεωνόταν σχεδόν ποτέ.
            next_run_time=datetime.now(timezone.utc),
        )
        sch.add_job(
            _job_gdelt_events,
            IntervalTrigger(minutes=30),
            id="gdelt_events",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=900,
            next_run_time=datetime.now(timezone.utc),
        )
        sch.add_job(
            _job_gdelt_gkg,
            IntervalTrigger(minutes=30),
            id="gdelt_gkg",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=900,
            next_run_time=datetime.now(timezone.utc),
        )
        sch.add_job(
            _job_intel_outcomes,
            CronTrigger(hour=5, minute=35),
            id="intel_outcomes",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        sch.add_job(
            _job_surety_opportunities,
            IntervalTrigger(hours=12),
            id="surety_opportunities",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            next_run_time=datetime.now(timezone.utc),
        )
        sch.add_job(
            _job_risk_resolve,
            IntervalTrigger(hours=24),
            id="risk_resolve",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        sch.add_job(
            _job_graph_outcomes,
            IntervalTrigger(hours=24),
            id="graph_outcomes",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        sch.add_job(
            _job_graph_model_health,
            CronTrigger(day_of_week="mon", hour=6, minute=0),
            id="graph_model_health",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        sch.add_job(
            _job_telegram_sense,
            IntervalTrigger(hours=3),
            id="telegram_sense",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=900,
        )
        sch.add_job(
            _job_cyber_watchtower,
            IntervalTrigger(hours=6),
            id="cyber_watchtower",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
        )
        sch.add_job(
            _job_spikes_prewarm,
            IntervalTrigger(minutes=30),
            id="spikes_prewarm",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
        )
        # 📈 ΧΑΑ daily closes — ΜΙΑ φορά/ημέρα, 18:10 (μετά το κλείσιμο!)
        if getattr(settings, "market_prices_enabled", True):
            sch.add_job(
                _job_market_prices,
                CronTrigger(hour=18, minute=10, timezone="Europe/Athens"),
                id="market_prices_daily",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,
            )
            # 📌 Early warnings (events χωρίς κίνηση) μετά τις τιμές!
            sch.add_job(
                _job_early_warnings,
                CronTrigger(hour=18, minute=30, timezone="Europe/Athens"),
                id="early_warnings_daily",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,
            )
            # 🎯 Brier resolve (10ημ horizon) — λίγο μετά!
            sch.add_job(
                _job_resolve_move_predictions,
                CronTrigger(hour=18, minute=40, timezone="Europe/Athens"),
                id="move_predictions_resolve",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,
            )
            # 🧠 LLM σύνοψη ημέρας (explained moves) — 18:50
            sch.add_job(
                _job_market_brief,
                CronTrigger(hour=18, minute=50, timezone="Europe/Athens"),
                id="market_brief_daily",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,
            )
        # 📊 Eurostat macro — weekly (monthly/semiannual sources)
        sch.add_job(
            _job_eurostat_sync,
            CronTrigger(day_of_week="sun", hour=6, minute=20,
                        timezone="Europe/Athens"),
            id="eurostat_sync",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        # 📊 Financials backfill — ΟΛΟΣ ο γράφος, 20/run ανά 30' (incremental!)
        if getattr(settings, "financials_backfill_enabled", True):
            sch.add_job(
                _job_financials_backfill,
                IntervalTrigger(minutes=30),
                id="financials_backfill",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=1800,
                            )
        # 📰 Euro2day RSS — κάθε 30' (checksum dedupe → unchanged σχεδόν πάντα!)
        if getattr(settings, "euro2day_enabled", True):
            sch.add_job(
                _job_euro2day,
                IntervalTrigger(minutes=30),
                id="euro2day_ingest",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=900,
            )
        # 🏛 Ανακοινώσεις ΧΑ (Euronext) — κάθε 30' (12 τελευταίες/σελίδα!)
        if getattr(settings, "xa_announcements_enabled", True):
            sch.add_job(
                _job_xaa_announcements,
                IntervalTrigger(minutes=30),
                id="xa_announcements_ingest",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=900,
                next_run_time=datetime.now(timezone.utc),
            )
        sch.add_job(
            _job_fundsense_deadlines,
            IntervalTrigger(hours=12),
            id="fundsense_deadlines",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
                    )
        # 🤖 ML: weekly retrain του discount model — Κυριακή 05:00
        # (τα ΚΗΜΔΗΣ δεδομένα μεγαλώνουν καθημερινά → το μοντέλο φρεσκάει)
        sch.add_job(
            _job_ml_retrain,
            CronTrigger(day_of_week="sun", hour=5, minute=0),
            id="ml_retrain",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=86400,
        )
        sch.add_job(
            _job_tender_lifecycle,
            IntervalTrigger(hours=12),
            id="tender_lifecycle",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            # CATCH-UP στο boot: χωρίς αυτό, κάθε restart (deploy!) σπρώχνει
            # το πρώτο run +12h → σε συχνά deploys το job ΔΕΝ έτρεχε ΠΟΤΕ
            # (περιστατικό: 942 ληγμένα «active» tenders στο canary alert!).
            next_run_time=datetime.now(timezone.utc),
        )
        sch.add_job(
            _job_pending_drain,
            IntervalTrigger(minutes=2),
            id="pending_drain",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
        )
        # FISMA sanctions — daily 04:45 (Big 5 compliance/AML)
        sch.add_job(
            _job_sanctions_refresh,
            CronTrigger(hour=4, minute=45),
            id="sanctions_refresh",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200,
        )
        # Pre-tender σήματα Διαύγειας — καθημερινά 06:15
        sch.add_job(
            _job_pre_tender_signals,
            CronTrigger(hour=6, minute=15),
            id="pre_tender_signals",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200,
        )
        # Διαβουλεύσεις ΕΣΗΔΗΣ (RSS) — καθημερινά 06:05
        sch.add_job(
            _job_deliberations,
            CronTrigger(hour=6, minute=5),
            id="deliberations",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200,
        )
        # TED Europa ICT προκηρύξεις — καθημερινά 06:30
        sch.add_job(
            _job_ted_notices,
            CronTrigger(hour=6, minute=30),
            id="ted_notices",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200,
        )
        # Sites φορέων — καθημερινά 06:45
        sch.add_job(
            _job_ted_graph_enrich,
            CronTrigger(hour=7, minute=0),
            id="ted_graph_enrich",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200,
        )
        # TED graph enrichment: bounded XML buyer + fuzzy review (07:00)
        # Materialized chain backfill — bounded active-tender batches.
        sch.add_job(
            _job_chain_edges_backfill,
            IntervalTrigger(minutes=15),
            id="chain_edges_backfill",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=900,
        )
        if getattr(settings, "chain_edges_historical_enabled", True):
            sch.add_job(
                _job_chain_edges_historical,
                IntervalTrigger(minutes=max(
                    15, int(getattr(
                        settings, "chain_edges_historical_interval_min", 30)))),
                id="chain_edges_historical",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=900,
            )
        sch.add_job(
            _job_site_watch,
            CronTrigger(hour=6, minute=45),
            id="site_watch",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200,
        )
        # Γ0 — εξαγωγέας θεσμικών αναγνωριστών (ΟΠΣ/ΣΑΕ/ΑΔΑ/ΑΔΑΜ) — 06:50
        sch.add_job(
            _job_identifiers,
            CronTrigger(hour=6, minute=50),
            id="identifiers_g0",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200,
        )

    if settings.kimdis_opendata_enabled:
        # ΚΗΜΔΗΣ Open Data sync — ΗΜΕΡΗΣΙΟ incremental (contracts/payments/auctions)
        # CATCH-UP στο boot: χωρίς αυτό, κάθε restart (deploy!) μετατοπίζει το
        # πρώτο run +24h → σε συχνά deploys το job ΔΕΝ έτρεχε ΠΟΤΕ (περιστατικό
        # 18/10: 0 νέα contracts από 27/09!). Το max_interval 1440 του
        # _record_scheduler_run κρατά gate — δεν κάνει διπλά runs.
        sch.add_job(
            _job_kimdis_opendata,
            CronTrigger(hour=5, minute=15),
            id="kimdis_opendata",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            next_run_time=datetime.now(timezone.utc),
        )
        # Ενεργές προκηρύξεις (ΕΣΗΔΗΣ κλπ) — κάθε 6 ώρες. Το κρατικό API
        # ενημερώνεται ανά 24h και η πλήρης σάρωση φέρνει ~5.000 notices —
        # το 15λεπτο τρέξιμο πολεμούσε το rate limit (429) χωρίς λόγο.
        sch.add_job(
            _job_kimdis_notices_active,
            IntervalTrigger(hours=6),
            id="kimdis_notices_active",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )

    if settings.bi_compute_enabled:
        # BI materialized views — ημερήσιο recompute (ραντάρ, benchmarks, share, profiles)
        sch.add_job(
            _job_bi_compute,
            IntervalTrigger(hours=settings.bi_compute_interval_hours),
            id="bi_compute",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            # catch-up στο boot: χωρίς αυτό, κάθε deploy μετατοπίζει το run
                    )
        # Entity resolution (ΓΕΜΗ) — ημερήσιο, limited από το rate limit των 8/min
        sch.add_job(
            _job_entity_resolution,
            IntervalTrigger(hours=24),
            id="entity_resolution",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
                    )

    # Dark Wing — CLEARNET OSINT (XDART-Φ port) — isolated dirty pool.
    # DISABLED by default (fail-closed) — μόνο με darkweb_enabled=True!
    if settings.darkweb_enabled:
        sch.add_job(
            _job_darkweb_cycle,
            IntervalTrigger(seconds=max(300, settings.darkweb_collection_interval)),
            id="darkweb_cycle",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=900,
        )

    # 🤖 Κάλχας Proactive — ο Κάλχας ψάχνει μόνος του για τον χρήστη (30'!)
    sch.add_job(
        _job_kalchas_proactive,
        IntervalTrigger(minutes=30),
        id="kalchas_proactive",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=900,
        # CATCH-UP στο boot: χωρίς αυτό, κάθε deploy/restart ξαναρχίζει το
        # 30' interval και το proactive δεν έτρεχε ποτέ σε περιόδους deploys.
        next_run_time=datetime.now(timezone.utc),
    )

    # 📅 Daily Cron catch-up — ωριαίο check για «χαμένα» ημερήσια jobs
    # (restart στην ώρα τους = χάνονται· χωρίς persistent jobstore).
    sch.add_job(
        _job_boot_cron_catchup,
        IntervalTrigger(hours=1),
        id="boot_cron_catchup",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=45),
    )

    # 🧹 Stale-runs janitor κάθε 10' — κλείνει «running» runs που κόπηκαν
    # (restart/OOM). Χωρίς αυτό, blockάρουν τα stale alerts για πάντα.
    sch.add_job(
        _job_scheduler_heartbeat,
        IntervalTrigger(minutes=1),
        id="scheduler_heartbeat",
        max_instances=1,
        coalesce=True,
        next_run_time=datetime.now(timezone.utc),
    )
    sch.add_job(
        _job_intel_watch,
        IntervalTrigger(minutes=30),
        id="intel_watch",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=600,
    )
    sch.add_job(
        _job_match_drain,
        IntervalTrigger(minutes=2),
        id="match_drain",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=120,
    )
    sch.add_job(
        _job_stale_runs_janitor,
        IntervalTrigger(minutes=10),
        id="stale_runs_janitor",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )

    # Heavy analytics/collector jobs are owned by scripts.run_collector_worker
    # when enabled. Keeping them out of this loop prevents scheduler starvation.
    if getattr(settings, "collector_worker_enabled", False):
        for _jid in (
            "bi_compute", "entity_resolution", "financials_backfill",
            "market_graph_enrich", "participation_extract", "scout",
            "kimdis_notices_active", "isupplies_discovery", "graph_cycle",
            "tender_graph", "market_graph_refresh", "market_sanctions_refresh",
            "portfolio_sentinel", "fundsense_ingest", "investsense_ingest",
        ):
            try:
                sch.remove_job(_jid)
            except Exception:  # noqa: BLE001
                pass
    if getattr(settings, "matcher_worker_enabled", False):
        for _jid in ("pending_drain", "match_drain"):
            try:
                sch.remove_job(_jid)
            except Exception:  # noqa: BLE001
                pass
    sch.start()
    # ── Catch-up στο boot (generic) — ΜΕΤΑ το start (τότε υπάρχει
    # next_run_time). Interval jobs ξεκινούν με stagger 15-240s αντί να
    # περιμένουν interval. Χωρίς αυτό, κάθε deploy μετατοπίζει το run και
    # jobs με μεγάλο interval ΔΕΝ τρέχουν ποτέ (kimdis/bi_compute: 19 μέρες).
    from datetime import timedelta as _td

    _boot = datetime.now(timezone.utc)
    _caught = 0
    # ΣΤΟΧΕΥΜΕΝΟ catch-up — ΟΧΙ πλημμύρα στο heavy queue:
    # (α) οι crawlers πρώτοι (άμεσα), (β) skip τα βαριά/εξαρτημένα,
    # (γ) τα συχνά (interval < 2h) θα τρέξουν μόνα τους σύντομα,
    # (δ) catch-up μόνο στα σπάνια (>=2h) που χάνονται με τα deploys.
    try:
        asyncio.get_running_loop().create_task(_run_boot_interval_catchup(sch))
    except RuntimeError:
        pass
    # Spread recurring jobs so 15/30-minute intervals do not all fire on the
    # same second (the resulting burst starves the event loop).
    for _idx, _job in enumerate(sorted(sch.get_jobs(), key=lambda j: j.id)):
        if _job.id in ("scheduler_heartbeat", "match_drain", "pending_drain"):
            continue
        _nrt = getattr(_job, "next_run_time", None)
        if _nrt is None or _nrt.tzinfo is None:
            continue
        try:
            _job.modify(next_run_time=_nrt + _td(seconds=(_idx % 12) * 5))
        except Exception:  # noqa: BLE001
            pass

    _start_heartbeat_thread()
    _scheduler = sch
    _jobs = sorted(job.id for job in sch.get_jobs())
    logger.info("scheduler: {} jobs registered: {}", len(_jobs), ", ".join(_jobs))
    logger.info(
        "scheduler started — isupplies_active={}m diavgeia_active={}m kimdis_active={}m eshdis_active={}m completed={}h enrichment=30m",
        settings.crawler_active_interval_min,
        settings.crawler_diavgeia_interval_min,
        settings.crawler_kimdis_interval_min,
        settings.crawler_eshdis_interval_min,
        settings.crawler_completed_interval_hours,
    )
    if settings.notifications_enabled:
        logger.info(
            "scheduler: notifications sweep every {}m",
            settings.notifications_interval_min,
        )
    if settings.agents_auto_enabled:
        logger.info(
            "scheduler: agents auto-runner every {}m (min_score={}, batch={})",
            settings.agents_auto_interval_min,
            settings.agents_auto_min_match_score,
            settings.agents_auto_batch_size,
        )
    return sch


def shutdown_scheduler() -> None:
    global _scheduler
    _HEARTBEAT_STOP.set()
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("scheduler stopped")
    _scheduler = None


def get_scheduler() -> AsyncIOScheduler | None:
    return _scheduler
