"""Auto-runner για AI agents.

Εντοπίζει διαγωνισμούς που:
1. Έχουν enriched detail (PDF / περιγραφή).
2. Έχουν τουλάχιστον ένα catalog match με score ≥ threshold (κάποιος
   προμηθευτής ενδιαφέρεται).
3. Δεν έχουν ήδη completed Tender Analyzer report.

Τρέχει τον Analyzer (και optional τον Pricing Intelligence) για κάθε ένα.
Cap στον αριθμό tenders ανά κύκλο ώστε να ελέγχουμε το κόστος.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.agents.price_intelligence import analyze_pricing
from backend.core.agents.tender_analyzer import analyze_tender
from backend.db.mongo import get_db
from backend.db.repositories import agent_report_repo
from backend.models.tender import Tender

# Πόσες αποτυχημένες απόπειρες analyzer σε 24h «μπλοκάρουν» ένα tender —
# αποτρέπει το άπειρο κάψιμο tokens σε μόνιμα προβληματικούς διαγωνισμούς.
MAX_AUTO_FAILED_ATTEMPTS = 3


async def _candidate_tenders(min_score: float, limit: int) -> list[ObjectId]:
    """Tender ids όπου έχει βρεθεί ισχυρό match και είναι ακόμα ενεργοί.

    Χρησιμοποιεί aggregation στο matches collection.
    """
    db = get_db()
    pipeline: list[dict[str, Any]] = [
        {"$match": {"score": {"$gte": min_score}}},
        {"$group": {"_id": "$tender_id", "max_score": {"$max": "$score"}}},
        {"$sort": {"max_score": -1}},
        {"$limit": max(limit * 4, 20)},  # over-fetch — θα φιλτράρουμε παρακάτω
    ]
    tender_ids = [d["_id"] async for d in db.matches.aggregate(pipeline)]
    if not tender_ids:
        return []

    # Κράτα μόνο active + enriched, χωρίς analyzer report
    now = datetime.now(timezone.utc)
    cursor = db.tenders.find(
        {
            "_id": {"$in": tender_ids},
            "status": "active",
            "detail_fetched": True,
            "$or": [
                {"deadline": {"$exists": False}},
                {"deadline": None},
                {"deadline": {"$gte": now}},
            ],
        },
        projection={"_id": 1},
    )
    eligible: list[ObjectId] = [d["_id"] async for d in cursor]

    # Φιλτράρισμα: όχι ήδη completed analyzer report (global, user_id=null)
    if not eligible:
        return []
    existing_cursor = db.agent_reports.find(
        {
            "tender_id": {"$in": eligible},
            "kind": "tender_analyzer",
            "user_id": None,
            "status": "completed",
        },
        projection={"tender_id": 1},
    )
    already_done = {d["tender_id"] async for d in existing_cursor}

    # Cap στις μόνιμες αποτυχίες: tender που αποτυγχάνει συνεχώς ΔΕΝ πρέπει
    # να ξανακαίει full V4-Pro token budget κάθε 15 λεπτά για πάντα.
    # Μετράμε failed attempts της τελευταίας ώρας· πάνω από MAX_AUTO_FAILED
    # το tender βγαίνει εκτός υποψηφίων μέχρι να περάσουν 24 ώρες.
    failed_cursor = db.agent_reports.find(
        {
            "tender_id": {"$in": eligible},
            "kind": "tender_analyzer",
            "user_id": None,
            "status": "failed",
            "updated_at": {"$gte": now - timedelta(hours=24)},
        },
        projection={"tender_id": 1, "updated_at": 1},
    )
    recent_fails: dict[ObjectId, int] = {}
    async for d in failed_cursor:
        recent_fails[d["tender_id"]] = recent_fails.get(d["tender_id"], 0) + 1
    blocked = {
        tid for tid, count in recent_fails.items() if count >= MAX_AUTO_FAILED_ATTEMPTS
    }
    if blocked:
        logger.warning(
            "agents auto-runner: {} tender(s) excluded ({} failed analyzer attempts/24h)",
            len(blocked), MAX_AUTO_FAILED_ATTEMPTS,
        )

    pending = [tid for tid in eligible if tid not in already_done and tid not in blocked]
    return pending[:limit]


async def auto_run_agents() -> dict[str, Any]:
    """Sweep: εντόπισε υποψήφιους και τρέξε agents."""
    settings = get_settings()
    if not settings.agents_auto_enabled:
        return {"skipped": True, "reason": "agents_auto_enabled=False"}

    candidates = await _candidate_tenders(
        min_score=settings.agents_auto_min_match_score,
        limit=settings.agents_auto_batch_size,
    )
    if not candidates:
        return {"checked": 0, "analyzed": 0, "priced": 0}

    logger.info(
        "agents auto-runner: {} candidate tender(s) at score>={}",
        len(candidates), settings.agents_auto_min_match_score,
    )

    db = get_db()
    analyzed = 0
    priced = 0
    drafted = 0
    failures = 0

    for tid in candidates:
        doc = await db.tenders.find_one({"_id": tid})
        if not doc:
            continue
        try:
            tender = Tender.model_validate(doc)
        except Exception as e:
            logger.warning("auto-runner: invalid tender {}: {}", tid, e)
            continue

        try:
            await agent_report_repo.ensure_indexes()
            rep = await analyze_tender(tender, catalog=None, user_id=None, persist=True)
            if rep.status == "completed":
                analyzed += 1
            else:
                failures += 1
                logger.warning(
                    "auto-runner: analyzer failed for {}: {}",
                    tender.source_id, rep.error,
                )
                continue
        except Exception as e:
            failures += 1
            logger.exception("auto-runner: analyzer crashed for {}: {}", tender.source_id, e)
            continue

        if settings.agents_auto_run_pricing:
            try:
                rep_p = await analyze_pricing(tender, user_id=None, persist=True)
                if rep_p.status == "completed":
                    priced += 1
            except Exception as e:
                logger.exception(
                    "auto-runner: pricing crashed for {}: {}",
                    tender.source_id, e,
                )

        if settings.agents_auto_run_drafter:
            # Quality-first: V4-Pro draft με το πλήρες tender context.
            # Ο drafter τρέχει GLOBAL (χωρίς user catalog) — ο per-user draft
            # με τα συγκεκριμένα προϊόντα παράγεται όταν ο χρήστης ανοίξει το
            # match (intelligence bundle). Εδώ κερδίζουμε το "draft έτοιμο
            # πριν μπεις στο inbox" χωρίς να πολλαπλασιάζουμε το κόστος ανά user.
            try:
                from backend.core.agents.service import get_or_create_proposal_draft

                out = await get_or_create_proposal_draft(tender.id, user_id=None)
                if out.get("status") == "completed":
                    drafted += 1
            except Exception as e:
                logger.exception(
                    "auto-runner: drafter crashed for {}: {}",
                    tender.source_id, e,
                )

    logger.info(
        "agents auto-runner done — analyzed={} priced={} drafted={} failures={}",
        analyzed, priced, drafted, failures,
    )
    return {
        "checked": len(candidates),
        "analyzed": analyzed,
        "priced": priced,
        "drafted": drafted,
        "failures": failures,
    }
