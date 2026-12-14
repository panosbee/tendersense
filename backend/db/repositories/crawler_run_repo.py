"""Crawler run ledger and source-health projections."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from pymongo import DESCENDING, ReturnDocument

from backend.db.mongo import get_db
from backend.models.base import utcnow

COLLECTION = "crawler_runs"
SOURCE_ORDER = ("isupplies", "diavgeia", "kimdis", "eshdis")
BACKGROUND_ORDER = (
    "enrich_details",
    "notifications_sweep",
    "agents_auto_runner",
    "isupplies_discovery",
    "dedup_sweep",
    "dedup_backfill",
    "dedup_merge",
    "priority_alerts",
    "admin_alerts",
    "deadline_reminders",
    "pending_drain",
    "insights_digest",
    "kimdis_opendata",
    "bi_compute",
    "entity_resolution",
)
RUN_SOURCE_ORDER = SOURCE_ORDER + BACKGROUND_ORDER
TOP_LEVEL_NUMERIC_KEYS = (
    "discovered",
    "indexed",
    "matches_persisted",
    "inserted",
    "updated",
    "checked",
    "found",
    "new",
    "users_checked",
    "telegram_sent",
    "email_sent",
    "analyzed",
    "priced",
    "drafted",
    "alerts_sent",
    "merged",
)


def _serialize_value(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _serialize_value(nested) for key, nested in value.items()}
    if isinstance(value, list):
        return [_serialize_value(item) for item in value]
    return value


def _serialize(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in doc.items():
        out[key] = _serialize_value(value)
    if "_id" in out:
        out["id"] = out.pop("_id")
    return out


def _duration_ms(started_at: datetime, ended_at: datetime) -> int:
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    if ended_at.tzinfo is None:
        ended_at = ended_at.replace(tzinfo=timezone.utc)
    return max(0, int((ended_at - started_at).total_seconds() * 1000))


def _age_minutes(value: datetime | None) -> int | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return max(0, int((utcnow() - value).total_seconds() // 60))


async def start_run(
    *,
    source: str,
    trigger: str,
    params: dict[str, Any] | None = None,
) -> ObjectId:
    now = utcnow()
    result = await get_db()[COLLECTION].insert_one(
        {
            "source": source,
            "trigger": trigger,
            "status": "running",
            "params": params or {},
            "started_at": now,
            "created_at": now,
            "updated_at": now,
        }
    )
    return result.inserted_id


async def finish_run(
    run_id: ObjectId,
    *,
    stats: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any] | None:
    now = utcnow()
    existing = await get_db()[COLLECTION].find_one({"_id": run_id})
    if not existing:
        return None
    stats = stats or {}
    status = "failed" if error else "succeeded"
    set_fields: dict[str, Any] = {
        "status": status,
        "stats": stats,
        "updated_at": now,
        "completed_at": now,
        "finished_at": now,
        "duration_ms": _duration_ms(existing.get("started_at") or now, now),
        "error": error,
    }
    for key in TOP_LEVEL_NUMERIC_KEYS:
        value = stats.get(key)
        if isinstance(value, (int, float)):
            set_fields[key] = int(value)
    # Terminal status πρώτης ολοκλήρωσης κερδίζει: exception στο
    # post-processing (π.χ. logging) ΔΕΝ μετατρέπει succeeded → failed.
    if existing.get("status") != "running":
        return existing
    doc = await get_db()[COLLECTION].find_one_and_update(
        {"_id": run_id, "status": "running"},
        {"$set": set_fields},
        return_document=ReturnDocument.AFTER,
    )
    return doc or existing


async def record_failure(
    *,
    source: str,
    trigger: str,
    params: dict[str, Any] | None,
    error: Exception,
) -> None:
    run_id = await start_run(source=source, trigger=trigger, params=params)
    await finish_run(run_id, error=f"{type(error).__name__}: {error}")


async def has_running(*, source: str, max_age_minutes: int = 120) -> bool:
    cutoff = utcnow() - timedelta(minutes=max_age_minutes)
    return await get_db()[COLLECTION].count_documents(
        {"source": source, "status": "running", "updated_at": {"$gte": cutoff}},
        limit=1,
    ) > 0


async def list_recent(
    *,
    source: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {}
    if source:
        query["source"] = source
    cursor = (
        get_db()[COLLECTION]
        .find(query)
        .sort("started_at", DESCENDING)
        .limit(max(1, min(200, int(limit))))
    )
    return [_serialize(doc) async for doc in cursor]


async def latest_by_source(
    sources: tuple[str, ...] = RUN_SOURCE_ORDER,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for source in sources:
        doc = await get_db()[COLLECTION].find_one(
            {"source": source},
            sort=[("started_at", DESCENDING)],
        )
        if doc:
            out[source] = _serialize(doc)
    return out


async def background_health() -> list[dict[str, Any]]:
    db = get_db()
    latest = await latest_by_source(BACKGROUND_ORDER)
    health: list[dict[str, Any]] = []
    since_24h = utcnow() - timedelta(hours=24)
    for source in BACKGROUND_ORDER:
        last_run = latest.get(source)
        last_success_doc = await db[COLLECTION].find_one(
            {"source": source, "status": "succeeded"},
            sort=[("started_at", DESCENDING)],
        )
        running = await db[COLLECTION].count_documents(
            {"source": source, "status": "running"}, limit=1
        ) > 0
        failed_runs = await db[COLLECTION].count_documents(
            {"source": source, "status": "failed"}
        )
        # Τα «interrupted by restart» ΔΕΝ είναι αποτυχίες πηγής — είναι
        # δικά μας restarts/deploys· αλλιώς κάθε deploy σκάει false alert.
        failed_runs_24h = await db[COLLECTION].count_documents(
            {"source": source, "status": "failed",
             "started_at": {"$gte": since_24h},
             "error": {"$ne": "interrupted by restart"}}
        )
        total_runs = await db[COLLECTION].count_documents({"source": source})
        last_success = _serialize(last_success_doc) if last_success_doc else None
        health.append(
            {
                "source": source,
                "total_runs": total_runs,
                "failed_runs_total": failed_runs,
                "failed_runs_24h": failed_runs_24h,
                "running": running,
                "last_run": last_run,
                "last_success": last_success,
                "minutes_since_success": _age_minutes(last_success_doc.get("completed_at") if last_success_doc else None),
                "ok": bool(last_success and failed_runs_24h == 0 and not running),
            }
        )
    return health


async def source_health() -> list[dict[str, Any]]:
    db = get_db()
    latest = await latest_by_source()
    health: list[dict[str, Any]] = []
    since_24h = utcnow() - timedelta(hours=24)
    for source in SOURCE_ORDER:
        last_run = latest.get(source)
        last_success_doc = await db[COLLECTION].find_one(
            {"source": source, "status": "succeeded"},
            sort=[("started_at", DESCENDING)],
        )
        running = await db[COLLECTION].count_documents(
            {"source": source, "status": "running"}, limit=1
        ) > 0
        active_tenders = await db.tenders.count_documents(
            {"source": source, "status": "active", "duplicate_of": {"$exists": False}}
        )
        total_tenders = await db.tenders.count_documents(
            {"source": source, "duplicate_of": {"$exists": False}}
        )
        duplicate_tenders = await db.tenders.count_documents(
            {"source": source, "duplicate_of": {"$exists": True}}
        )
        undetailed_tenders = await db.tenders.count_documents(
            {
                "source": source,
                "duplicate_of": {"$exists": False},
                "$or": [
                    {"detail_fetched": False},
                    {"detail_fetched": {"$exists": False}},
                ],
            }
        )
        detail_failures = await db.tenders.count_documents(
            {
                "source": source,
                "duplicate_of": {"$exists": False},
                "fetch_failures": {"$gt": 0},
            }
        )
        failed_recent = await db[COLLECTION].count_documents(
            {"source": source, "status": "failed"}
        )
        # Τα «interrupted by restart» ΔΕΝ είναι αποτυχίες πηγής — είναι
        # δικά μας restarts/deploys· αλλιώς κάθε deploy σκάει false alert.
        failed_runs_24h = await db[COLLECTION].count_documents(
            {"source": source, "status": "failed",
             "started_at": {"$gte": since_24h},
             "error": {"$ne": "interrupted by restart"}}
        )
        last_success = _serialize(last_success_doc) if last_success_doc else None
        health.append(
            {
                "source": source,
                "active_tenders": active_tenders,
                "total_tenders": total_tenders,
                "duplicate_tenders": duplicate_tenders,
                "undetailed_tenders": undetailed_tenders,
                "detail_failures": detail_failures,
                "failed_runs_total": failed_recent,
                "failed_runs_24h": failed_runs_24h,
                "running": running,
                "last_run": last_run,
                "last_success": last_success,
                "minutes_since_success": _age_minutes(last_success_doc.get("completed_at") if last_success_doc else None),
                "ok": bool(last_success and failed_runs_24h == 0 and not running),
            }
        )
    return health
