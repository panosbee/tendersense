"""Org-scoped Portfolio Sentinel for Enterprise+ / advisor orgs.

The legacy `market_graph.sentinel` remains available for platform users with no
Host org. This layer keeps watchlists, alerts and baselines per organization.
"""
from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from backend.core.market_graph.sentinel import (
    _activity_windows,
    assess_activity,
    build_alert,
    persons_hash,
    run_sentinel as run_legacy_sentinel,
)
from backend.db.mongo import get_db

WATCH = "invest_sentinel_watch"
COMPANY_STATE = "sentinel_company_state"
ORG_STATE = "portfolio_sentinel_state"
ALERTS = "portfolio_alerts"


def _state_id(org_id: Any) -> str:
    return f"org:{org_id}"


async def watch_vats(db: Any, org_id: Any) -> list[str]:
    rows = await db[WATCH].find(
        {"org_id": org_id}, {"vat": 1}).to_list(500)
    return [str(r["vat"]) for r in rows if r.get("vat")]


async def add_watch(db: Any, org_id: Any, vat: str, user_id: Any) -> None:
    await db[WATCH].update_one(
        {"org_id": org_id, "vat": vat},
        {"$setOnInsert": {
            "org_id": org_id, "vat": vat, "created_by": user_id,
            "created_at": datetime.now(UTC),
        }},
        upsert=True,
    )


async def remove_watch(db: Any, org_id: Any, vat: str) -> None:
    await db[WATCH].delete_one({"org_id": org_id, "vat": vat})
    await db[ALERTS].delete_many({"org_id": org_id, "vat": vat})
    await db[COMPANY_STATE].delete_one({"org_id": org_id, "vat": vat})


async def mark_seen(db: Any, org_id: Any) -> int:
    result = await db[ALERTS].update_many(
        {"org_id": org_id, "seen": False},
        {"$set": {"seen": True, "seen_at": datetime.now(UTC)}},
    )
    return int(result.modified_count or 0)


async def feed(db: Any, org_id: Any, limit: int = 50) -> dict[str, Any]:
    vats = await watch_vats(db, org_id)
    monitored = []
    if vats:
        monitored = await db.market_companies.find(
            {"vat": {"$in": vats}},
            {"_id": 0, "vat": 1, "name": 1, "cpv2_name": 1,
             "n_orgs": 1}).to_list(500)
    alerts = []
    if vats:
        alerts = await db[ALERTS].find(
            {"org_id": org_id, "vat": {"$in": vats}},
            {"_id": 0, "org_id": 0}).sort("created_at", -1).limit(
            max(1, min(200, limit))).to_list(200)
    for alert in alerts:
        if alert.get("created_at") is not None:
            alert["created_at"] = alert["created_at"].isoformat()
    state = await db[ORG_STATE].find_one({"_id": _state_id(org_id)}) or {}
    return {
        "monitored": [{
            "vat": m.get("vat"), "name": m.get("name"),
            "sector": m.get("cpv2_name"), "n_orgs": m.get("n_orgs"),
        } for m in monitored],
        "alerts": alerts,
        "unread": sum(1 for a in alerts if not a.get("seen")),
        "last_run_at": (state.get("last_at").isoformat()
                        if state.get("last_at") else None),
        "note": ("Deterministic early-warning από δημόσια δεδομένα "
                 "(ΚΗΜΔΗΣ/ΓΕΜΗ/κυρώσεις) — ενημέρωση, όχι σύσταση."),
    }


async def run_org_sentinel(
    org_id: Any, *, dry_run: bool = False,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    db = get_db()
    now = datetime.now(UTC)
    vats = await watch_vats(db, org_id)
    targets = []
    if vats:
        targets = await db.market_companies.find(
            {"vat": {"$in": vats}},
            {"vat": 1, "name": 1, "gemi": 1, "sanctions": 1,
             "n_orgs": 1, "cpv2_name": 1}).to_list(500)
    state = await db[ORG_STATE].find_one({"_id": _state_id(org_id)}) or {}
    last_at = state.get("last_at")
    company_states = {
        str(s.get("vat")): s
        async for s in db[COMPANY_STATE].find({"org_id": org_id})
    }
    stats: dict[str, Any] = {
        "org_id": str(org_id), "monitored": len(targets),
        "alerts": 0, "dry_run": bool(dry_run),
    }
    alerts: list[dict[str, Any]] = []
    if vats:
        activity = await _activity_windows(db, vats, now)
        month_bucket = now.strftime("%Y-%m")
        for target in targets:
            vat = str(target.get("vat"))
            company = str(target.get("name") or "")
            previous = company_states.get(vat) or {}
            act = activity.get(vat) or {}
            found = assess_activity(
                act.get("eur_cur", 0.0), act.get("eur_prev", 0.0),
                int(act.get("n_cur", 0)), int(act.get("n_prev", 0)))
            if found:
                alerts.append(build_alert(
                    vat=vat, company=company,
                    sig={
                        **found, "bucket": month_bucket,
                        "title": ("📉 Πτώση αναθέσεων"
                                  if found["kind"] == "activity_drop"
                                  else "📈 Άνοδος αναθέσεων"),
                    },
                    now=now, org_id=org_id,
                ))
            if last_at:
                async for edge in db.market_graph_edges.find(
                        {"relation": {"$in": ["PARTNERED_WITH", "CO_BID_WITH"]},
                         "$or": [{"src_key": vat}, {"dst_key": vat}],
                         "first_at": {"$gte": last_at}},
                        {"src_key": 1, "src_label": 1, "dst_key": 1,
                         "dst_label": 1, "relation": 1, "_id": 0}).limit(3):
                    other = (edge.get("dst_label")
                             if edge.get("src_key") == vat
                             else edge.get("src_label"))
                    alerts.append(build_alert(
                        vat=vat, company=company,
                        sig={
                            "kind": "new_partner", "severity": "info",
                            "key": f"{edge.get('src_key')}:{edge.get('dst_key')}",
                            "title": "🤝 Νέα συνεργασία/κοινοπραξία",
                            "detail": f"Με {str(other)[:60]} "
                                      f"({edge.get('relation')})",
                        },
                        now=now, org_id=org_id,
                    ))
            gemi = target.get("gemi") or {}
            if gemi.get("found") and gemi.get("persons") is not None:
                current_hash = persons_hash(gemi.get("persons"))
                previous_hash = previous.get("persons_hash")
                if previous_hash and previous_hash != current_hash:
                    alerts.append(build_alert(
                        vat=vat, company=company,
                        sig={
                            "kind": "ownership_change", "severity": "high",
                            "key": current_hash[:8],
                            "title": "👥 Αλλαγή διοίκησης/ιδιοκτησίας (ΓΕΜΗ)",
                            "detail": "Τα πρόσωπα της εταιρείας άλλαξαν "
                                      "από τον τελευταίο έλεγχο!",
                        },
                        now=now, org_id=org_id,
                    ))
            sanctions = target.get("sanctions") or {}
            if sanctions.get("hit") and not previous.get("sanctions_alerted_at"):
                entry = ((sanctions.get("entries") or [{}])[0].get("name") or "")
                alerts.append(build_alert(
                    vat=vat, company=company,
                    sig={
                        "kind": "sanctions_hit", "severity": "high",
                        "key": "sanctions",
                        "title": "🚫 Νέο sanctions hit",
                        "detail": f"Αντιστοίχιση: {str(entry)[:70]}",
                    },
                    now=now, org_id=org_id,
                ))

    stats["alerts"] = len(alerts)
    stats["duration_sec"] = round(time.perf_counter() - t0, 1)
    if dry_run:
        return {**stats, "sample": alerts[:5]}

    from pymongo import UpdateOne

    if alerts:
        ops = [
            UpdateOne(
                {"org_id": org_id, "dedup_key": alert["dedup_key"]},
                {"$setOnInsert": alert},
                upsert=True,
            )
            for alert in alerts
        ]
        result = await db[ALERTS].bulk_write(ops, ordered=False)
        stats["new_alerts"] = result.upserted_count or 0

    for target in targets:
        vat = str(target.get("vat"))
        gemi = target.get("gemi") or {}
        update: dict[str, Any] = {"updated_at": now}
        if gemi.get("found") and gemi.get("persons") is not None:
            update["persons_hash"] = persons_hash(gemi.get("persons"))
        if (target.get("sanctions") or {}).get("hit"):
            update["sanctions_alerted_at"] = now
        await db[COMPANY_STATE].update_one(
            {"org_id": org_id, "vat": vat},
            {"$set": update},
            upsert=True,
        )

    await db[ORG_STATE].update_one(
        {"_id": _state_id(org_id)},
        {"$set": {"last_at": now, "last_stats": stats}},
        upsert=True,
    )
    logger.info("portfolio sentinel org {}: {}", org_id, stats)
    return stats


async def run_all_sentinels(*, dry_run: bool = False) -> dict[str, Any]:
    db = get_db()
    legacy = await run_legacy_sentinel(dry_run=dry_run)
    org_ids = await db[WATCH].distinct("org_id")
    results = []
    for org_id in org_ids:
        try:
            results.append(await run_org_sentinel(org_id, dry_run=dry_run))
        except Exception as exc:  # noqa: BLE001
            logger.warning("portfolio sentinel org {} failed: {}", org_id, exc)
            results.append({"org_id": str(org_id), "error": str(exc)})
    return {"legacy": legacy, "orgs": results}


__all__ = [
    "ALERTS", "COMPANY_STATE", "ORG_STATE", "WATCH", "add_watch", "feed",
    "mark_seen", "remove_watch", "run_all_sentinels", "run_org_sentinel",
    "watch_vats",
]
