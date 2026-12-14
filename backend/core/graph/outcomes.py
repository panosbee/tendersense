"""Outcome ledger for unified graph evidence and research preview."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

FEEDBACK_COLLECTION = "graph_prediction_feedback"
LEDGER_COLLECTION = "graph_prediction_ledger"
OUTCOME_RELATION = "AWARDED_CONTRACT_TO"
DEFAULT_HORIZON_DAYS = 180
DEFAULT_GRACE_DAYS = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def feedback_key(*, module: str, org_id: Any, src: str, dst: str,
                 relation: str) -> str:
    raw = f"{module}|{org_id}|{src}|{dst}|{relation}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def add_feedback(
    db: Any,
    *,
    org_id: Any,
    user_id: Any,
    module: str,
    src: str,
    dst: str,
    relation: str,
    verdict: str,
    note: str = "",
    model_version: str | None = None,
) -> dict[str, Any]:
    if verdict not in ("useful", "not_useful", "unsure"):
        raise ValueError("invalid verdict")
    now = _now()
    key = feedback_key(module=module, org_id=org_id, src=src, dst=dst,
                       relation=relation)
    doc = {
        "_id": key, "module": module, "org_id": org_id, "user_id": user_id,
        "src": src, "dst": dst, "relation": relation, "verdict": verdict,
        "note": (note or "")[:1000], "model_version": model_version,
        "status": "open", "outcome": "pending", "outcome_relation": (
            OUTCOME_RELATION if relation == OUTCOME_RELATION else None),
        "created_at": now, "updated_at": now,
    }
    await db[FEEDBACK_COLLECTION].update_one(
        {"_id": key}, {"$set": doc}, upsert=True)
    return {k: v for k, v in doc.items() if k != "_id"}


async def resolve(
    db: Any,
    *,
    now: datetime | None = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    grace_days: int = DEFAULT_GRACE_DAYS,
) -> dict[str, int]:
    now = now or _now()
    stats = {"checked": 0, "hit": 0, "miss": 0, "pending": 0}
    async for f in db[FEEDBACK_COLLECTION].find(
            {"status": "open", "outcome_relation": OUTCOME_RELATION}):
        stats["checked"] += 1
        created = _dt(f.get("created_at"))
        if not created:
            continue
        if now < created + timedelta(days=grace_days):
            stats["pending"] += 1
            continue
        end = created + timedelta(days=horizon_days)
        edge = await db["graph_edges"].find_one({
            "relation": OUTCOME_RELATION,
            "src": f.get("src"), "dst": f.get("dst"),
            "valid_from": {"$gte": created, "$lte": end},
        })
        if edge:
            update = {"status": "resolved", "outcome": "hit",
                      "resolved_at": now, "outcome_source": "kimdis_contracts",
                      "outcome_edge": edge.get("edge_key")}
            stats["hit"] += 1
        elif now >= end:
            update = {"status": "resolved", "outcome": "miss",
                      "resolved_at": now, "outcome_source": "kimdis_contracts"}
            stats["miss"] += 1
        else:
            stats["pending"] += 1
            continue
        await db[FEEDBACK_COLLECTION].update_one(
            {"_id": f["_id"]}, {"$set": {**update, "updated_at": now}})
    return stats


async def readiness(db: Any) -> dict[str, Any]:
    total = await db[FEEDBACK_COLLECTION].count_documents({})
    resolved = await db[FEEDBACK_COLLECTION].count_documents(
        {"status": "resolved"})
    hits = await db[FEEDBACK_COLLECTION].count_documents(
        {"status": "resolved", "outcome": "hit"})
    return {"total": total, "resolved": resolved, "hits": hits,
            "needed": 50, "ready": resolved >= 50}



def ledger_key(*, model_version: str | None, org_id: Any, company: str,
               authority: str, day: str) -> str:
    raw = f"{model_version}|{org_id}|{company}|{authority}|{day}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def log_preview_predictions(
    db: Any,
    *,
    org_id: Any,
    user_id: Any,
    company: str,
    candidates: list[dict[str, Any]],
    model_version: str | None,
    now: datetime | None = None,
    limit: int = 10,
) -> int:
    """Persist preview predictions for later contract-outcome resolution.

    This is model telemetry, not user feedback. It stores only public
    company/authority identifiers and the model version/rank.
    """
    now = now or _now()
    day = now.date().isoformat()
    written = 0
    for row in (candidates or [])[:max(1, limit)]:
        authority = str(row.get("authority") or "").strip()
        if not company or not authority:
            continue
        key = ledger_key(model_version=model_version, org_id=org_id,
                         company=company, authority=authority, day=day)
        await db[LEDGER_COLLECTION].update_one(
            {"_id": key},
            {"$set": {
                "org_id": org_id, "user_id": user_id, "company": company,
                "authority": authority, "rank": int(row.get("rank") or 0),
                "band": row.get("band"), "model_version": model_version,
                "source": "research_preview", "predicted_at": now,
                "grace_days": DEFAULT_GRACE_DAYS,
                "horizon_days": DEFAULT_HORIZON_DAYS,
                "status": "open", "outcome": "pending",
                "updated_at": now,
            }, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )
        written += 1
    return written


async def resolve_ledger(
    db: Any,
    *,
    now: datetime | None = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    grace_days: int = DEFAULT_GRACE_DAYS,
) -> dict[str, int]:
    now = now or _now()
    stats = {"checked": 0, "hit": 0, "miss": 0, "pending": 0}
    async for f in db[LEDGER_COLLECTION].find({"status": "open"}):
        stats["checked"] += 1
        created = _dt(f.get("created_at") or f.get("predicted_at"))
        if not created:
            continue
        if now < created + timedelta(days=grace_days):
            stats["pending"] += 1
            continue
        end = created + timedelta(days=horizon_days)
        edge = await db["graph_edges"].find_one({
            "relation": OUTCOME_RELATION,
            "src": f.get("company"), "dst": f.get("authority"),
            "valid_from": {"$gt": created + timedelta(days=grace_days),
                           "$lte": end},
        })
        if edge:
            update = {"status": "resolved", "outcome": "hit",
                      "resolved_at": now, "outcome_source": "kimdis_contracts",
                      "outcome_edge": edge.get("edge_key")}
            stats["hit"] += 1
        elif now >= end:
            update = {"status": "resolved", "outcome": "miss",
                      "resolved_at": now, "outcome_source": "kimdis_contracts"}
            stats["miss"] += 1
        else:
            stats["pending"] += 1
            continue
        await db[LEDGER_COLLECTION].update_one(
            {"_id": f["_id"]}, {"$set": {**update, "updated_at": now}})
    return stats


async def ledger_readiness(db: Any) -> dict[str, Any]:
    total = await db[LEDGER_COLLECTION].count_documents({})
    resolved = await db[LEDGER_COLLECTION].count_documents(
        {"status": "resolved"})
    hits = await db[LEDGER_COLLECTION].count_documents(
        {"status": "resolved", "outcome": "hit"})
    return {"total": total, "resolved": resolved, "hits": hits,
            "needed": 50, "ready": resolved >= 50,
            "source": "research_preview_shadow"}
