"""Νυχτερινό Compliance Refresh — το Compliance Matrix δεν μένει ποτέ stale.

ΓΙΑΤΙ: τα cached reports παγώνουν την εικόνα που είδε ο χρήστης. Όταν αλλάζουν
οι κανόνες (π.χ. ατεκμηρίωτο ≠ missing), ανεβαίνουν έγγραφα Knowledge, ή
ολοκληρώνεται νέος analyzer, το report πρέπει να ξαναχτιστεί ΜΟΝΟ ΤΟΥ.

Τι κάνει ανά χρήστη (ενεργοί licensed suppliers με κατάλογο):
1. Παίρνει τα active matches σε ενεργούς διαγωνισμούς (score ≥ όριο).
2. Υποψήφια: reports που λείπουν (δημιουργία, μόνο δυνατά matches) ή είναι
   παλιότερα από ``compliance_refresh_min_age_hours`` (ανανέωση).
3. Τρέχει ΜΟΝΟ όπου υπάρχει ήδη ολοκληρωμένος analyzer (δεν ξοδεύει
   V4-Pro νυχτιάτικα για άγνωστα).
4. Φραγές: max ανά χρήστη + global max (settings).

Failure isolation: ένα tender/ένας χρήστης δεν ρίχνει το sweep.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.config import get_settings
from backend.db.mongo import get_db

REPORT_KIND = "compliance_matrix"
ANALYZER_KIND = "tender_analyzer"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def _pick_candidates(
    *,
    active_tender_ids: list[Any],
    score_by_tender: dict[Any, float],
    report_age_by_tender: dict[Any, datetime | None],
    analyzer_tender_ids: set[Any],
    cutoff: datetime,
    create_min_score: float,
    cap: int,
) -> list[Any]:
    """Καθαρή επιλογή (testable): missing → create (score gate), stale → refresh.

    Ταξινόμηση: πρώτα missing, μετά τα πιο «ώριμα» stale, ανά score φθίνουσα.
    """
    candidates: list[tuple[int, float, Any]] = []
    for tid in active_tender_ids:
        if tid not in analyzer_tender_ids:
            continue
        score = float(score_by_tender.get(tid) or 0.0)
        age = report_age_by_tender.get(tid)
        if age is None:
            if score >= create_min_score:
                candidates.append((0, -score, tid))  # missing
        elif age < cutoff:
            candidates.append((1, -score, tid))      # stale
    candidates.sort(key=lambda item: (item[0], item[1]))
    return [tid for _, _, tid in candidates[: max(0, cap)]]


async def _active_suppliers(db, limit: int) -> list[dict[str, Any]]:
    now = _now()
    users = await db["users"].find({
        "active": True,
        "license_status": "active",
        "$and": [{"$or": [{"role": "supplier"}, {"role": {"$exists": False}}]}],
        "$or": [{"license_expires_at": None}, {"license_expires_at": {"$gt": now}}],
    }).limit(limit).to_list(limit)
    if not users:
        return []
    with_catalog = set(await db["catalogs"].distinct(
        "user_id", {"user_id": {"$in": [u["_id"] for u in users]}, "deleted_at": None}))
    return [u for u in users if u["_id"] in with_catalog]


async def sweep_compliance_refresh() -> dict[str, Any]:
    """Ένα νυχτερινό πέρασμα για όλους τους ενεργούς πελάτες."""
    from backend.core.agents.service import (
        get_or_create_bid_no_bid_decision,
        get_or_create_compliance_matrix,
    )

    settings = get_settings()
    db = get_db()
    now = _now()
    cutoff = now - timedelta(hours=max(1, settings.compliance_refresh_min_age_hours))
    stats: dict[str, Any] = {
        "users": 0, "candidates": 0, "refreshed": 0, "bid_refreshed": 0,
        "skipped_no_analyzer": 0, "errors": 0, "global_cap_hit": False,
    }
    users = await _active_suppliers(db, settings.scout_max_users)
    stats["users"] = len(users)
    remaining_global = max(1, settings.compliance_refresh_global_max)

    for user in users:
        if remaining_global <= 0:
            stats["global_cap_hit"] = True
            break
        uid = user["_id"]
        try:
            match_rows = await db["matches"].find(
                {"user_id": uid, "product_deleted_at": None,
                 "score": {"$gte": settings.compliance_refresh_create_min_score}},
                {"tender_id": 1, "score": 1},
            ).sort("score", -1).limit(300).to_list(300)
            score_by_tender: dict[Any, float] = {}
            for m in match_rows:
                tid = m.get("tender_id")
                if tid is None:
                    continue
                score_by_tender[tid] = max(score_by_tender.get(tid, 0.0),
                                           float(m.get("score") or 0.0))
            if not score_by_tender:
                continue

            tender_ids = list(score_by_tender)
            active_docs = await db["tenders"].find(
                {"_id": {"$in": tender_ids}, "status": "active",
                 "$or": [{"deadline": None}, {"deadline": {"$exists": False}},
                         {"deadline": {"$gte": now}}]},
                {"_id": 1},
            ).to_list(len(tender_ids))
            active_ids = [d["_id"] for d in active_docs]
            if not active_ids:
                continue

            analyzer_docs = await db["agent_reports"].find(
                {"tender_id": {"$in": active_ids}, "kind": ANALYZER_KIND,
                 "status": "completed"},
                {"tender_id": 1, "user_id": 1},
            ).to_list(5000)
            analyzer_ids: set[Any] = set()
            for d in analyzer_docs:
                if d.get("user_id") in (None, uid):
                    analyzer_ids.add(d.get("tender_id"))

            report_docs = await db["agent_reports"].find(
                {"tender_id": {"$in": active_ids}, "kind": REPORT_KIND, "user_id": uid},
                {"tender_id": 1, "generated_at": 1, "updated_at": 1},
            ).to_list(5000)
            age_by_tender: dict[Any, datetime | None] = {}
            for d in report_docs:
                age_by_tender[d.get("tender_id")] = (
                    _as_dt(d.get("generated_at")) or _as_dt(d.get("updated_at")))

            candidates = _pick_candidates(
                active_tender_ids=active_ids,
                score_by_tender=score_by_tender,
                report_age_by_tender=age_by_tender,
                analyzer_tender_ids=analyzer_ids,
                cutoff=cutoff,
                create_min_score=settings.compliance_refresh_create_min_score,
                cap=min(settings.compliance_refresh_max_per_user, remaining_global),
            )
            stats["skipped_no_analyzer"] += sum(
                1 for t in active_ids if t not in analyzer_ids)
            stats["candidates"] += len(candidates)

            for tid in candidates:
                try:
                    await get_or_create_compliance_matrix(str(tid), user_id=uid, force=True)
                    stats["refreshed"] += 1
                    # Και το Bid/No-Bid: οι αποφάσεις/blockers/actions του
                    # χτίστηκαν πάνω στο ΠΑΛΙΟ compliance — φρεσκάρε τα μαζί.
                    try:
                        await get_or_create_bid_no_bid_decision(str(tid), user_id=uid, force=True)
                        stats["bid_refreshed"] = stats.get("bid_refreshed", 0) + 1
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("bid refresh failed user={} tender={}: {}", uid, tid, exc)
                    remaining_global -= 1
                except Exception as exc:  # noqa: BLE001
                    stats["errors"] += 1
                    logger.warning("compliance refresh failed user={} tender={}: {}", uid, tid, exc)
                if remaining_global <= 0:
                    stats["global_cap_hit"] = True
                    break
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            logger.warning("compliance refresh user {} failed: {}", user.get("email"), exc)

    logger.info("compliance refresh: {}", stats)
    return stats
