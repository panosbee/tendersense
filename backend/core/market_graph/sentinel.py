"""Portfolio Sentinel — 24/7 παρακολούθηση monitored εταιρειών (v0).

ΓΙΑΤΙ: το «Κενό #3» του Βασιλειάδη — external early-warning για εταιρείες
χαρτοφυλακίου/στόχους. Deterministic σήματα από τα ΔΙΚΑ ΜΑΣ δεδομένα:
- πτώση/άνοδος αναθέσεων (90μ vs προηγούμενο 90μ, €-σταθμισμένα)
- Νέα κοινοπραξία (PARTNERED_WITH/CO_BID με first_at μετά το τελευταίο run)
- Αλλαγή διοίκησης/ιδιοκτησίας (ΓΕΜΗ persons hash diff!)
- Νέο sanctions hit (transition — ποτέ επανάληψη!)
- Concentration (top φορέας share — metric, όχι alert)

Alerts → portfolio_alerts (dedup με $setOnInsert — ποτέ διπλά).
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger

from backend.core.market_graph.build import _eur_expr
from backend.db.mongo import get_db

ALERTS = "portfolio_alerts"
STATE = "portfolio_sentinel_state"

ACTIVITY_DROP_RATIO = 0.5   # <50% του προηγούμενου 90μ → alert
ACTIVITY_RISE_RATIO = 2.0
MIN_BASE_EUR = 20_000.0     # ελάχιστη βάση για νόημα


def persons_hash(persons: list[dict[str, Any]] | None) -> str:
    """Σταθερό hash διοίκησης/ιδιοκτησίας (pure) — hash diff = change!"""
    rows = sorted(
        (str(p.get("name") or ""), str(p.get("role") or ""),
         str(p.get("pct") if p.get("pct") is not None else ""))
        for p in (persons or []))
    blob = json.dumps(rows, ensure_ascii=False)
    return hashlib.md5(blob.encode("utf-8")).hexdigest()


def assess_activity(cur: float, prev: float, n_cur: int, n_prev: int
                    ) -> dict[str, Any] | None:
    """Πτώση/άνοδος δημόσιας δραστηριότητας (pure)."""
    if prev < MIN_BASE_EUR:
        return None
    ratio = cur / prev if prev > 0 else 0.0
    if ratio < ACTIVITY_DROP_RATIO and n_prev >= 2:
        return {"kind": "activity_drop", "severity": "high",
                "ratio": round(ratio, 2),
                "detail": (f"Δημόσια ροή 90μ: {cur:,.0f}€ vs "
                           f"{prev:,.0f}€ πριν (n {n_cur} vs {n_prev})")}
    if ratio > ACTIVITY_RISE_RATIO:
        return {"kind": "activity_rise", "severity": "info",
                "ratio": round(ratio, 2),
                "detail": (f"Άνοδος ροής: {cur:,.0f}€ vs {prev:,.0f}€ "
                           f"(×{ratio:.1f})")}
    return None


def build_alert(*, vat: str, company: str, sig: dict[str, Any],
                now: datetime, org_id: Any = None) -> dict[str, Any]:
    """Alert doc with a stable dedup key; org-scoped when org_id is given."""
    key = ":".join(str(v) for v in (
        sig.get("kind"), vat, sig.get("bucket") or sig.get("key") or ""))
    alert = {
        "dedup_key": key,
        "vat": vat,
        "company": str(company or "")[:80],
        "kind": sig.get("kind"),
        "severity": sig.get("severity") or "info",
        "title": sig.get("title") or "",
        "detail": sig.get("detail") or "",
        "created_at": now,
    }
    if org_id is not None:
        alert["org_id"] = org_id
        alert["seen"] = False
    return alert


async def _activity_windows(db: Any, vats: list[str], now: datetime
                            ) -> dict[str, dict[str, float]]:
    """€ + n ανά vat: τελευταίο 90μ vs προηγούμενο 90μ (batch aggregation)."""
    cur_start = now - timedelta(days=90)
    prev_start = now - timedelta(days=180)
    pipeline = [
        {"$match": {"contractors.0": {"$exists": True}}},
        {"$unwind": "$contractors"},
        {"$match": {"contractors.vat_number": {"$in": vats}}},
        {"$group": {
            "_id": "$contractors.vat_number",
            "eur_cur": {"$sum": {"$cond": [
                {"$gte": [{"$ifNull": ["$contract_signed_date", prev_start]},
                          cur_start]},
                _eur_expr(), 0]}},
            "eur_prev": {"$sum": {"$cond": [
                {"$and": [
                    {"$gte": ["$contract_signed_date", prev_start]},
                    {"$lt": ["$contract_signed_date", cur_start]}]},
                _eur_expr(), 0]}},
            "n_cur": {"$sum": {"$cond": [
                {"$gte": [{"$ifNull": ["$contract_signed_date", prev_start]},
                          cur_start]}, 1, 0]}},
            "n_prev": {"$sum": {"$cond": [
                {"$and": [
                    {"$gte": ["$contract_signed_date", prev_start]},
                    {"$lt": ["$contract_signed_date", cur_start]}]},
                1, 0]}},
        }},
    ]
    out: dict[str, dict[str, float]] = {}
    async for r in db.kimdis_contracts.aggregate(pipeline, allowDiskUse=True):
        out[str(r["_id"])] = {
            "eur_cur": float(r.get("eur_cur") or 0.0),
            "eur_prev": float(r.get("eur_prev") or 0.0),
            "n_cur": int(r.get("n_cur") or 0),
            "n_prev": int(r.get("n_prev") or 0),
        }
    return out


async def run_sentinel(*, dry_run: bool = False) -> dict[str, Any]:
    t0 = time.perf_counter()
    db = get_db()
    now = datetime.now(UTC)

    state = await db[STATE].find_one({"_id": "state"}) or {}
    last_at = state.get("last_at")

    targets = [d async for d in db.market_companies.find(
        {"monitored": True},
        {"vat": 1, "name": 1, "gemi": 1, "sanctions": 1, "n_orgs": 1,
         "cpv2_name": 1})]
    vats = [str(t.get("vat")) for t in targets]
    stats: dict[str, Any] = {"monitored": len(targets), "alerts": 0,
                             "dry_run": bool(dry_run)}

    alerts: list[dict[str, Any]] = []
    if vats:
        activity = await _activity_windows(db, vats, now)
        month_bucket = now.strftime("%Y-%m")

        for t in targets:
            vat = str(t.get("vat"))
            company = str(t.get("name") or "")

            act = activity.get(vat) or {}
            a = assess_activity(act.get("eur_cur", 0.0),
                                act.get("eur_prev", 0.0),
                                int(act.get("n_cur", 0)),
                                int(act.get("n_prev", 0)))
            if a:
                alerts.append(build_alert(
                    vat=vat, company=company,
                    sig={**a, "bucket": month_bucket,
                         "title": ("📉 Πτώση αναθέσεων"
                                   if a["kind"] == "activity_drop"
                                   else "📈 Άνοδος αναθέσεων")},
                    now=now))

            # νέες κοινοπραξίες/συνεργασίες από το τελευταίο run
            if last_at:
                async for e in db.market_graph_edges.find(
                        {"relation": {"$in": ["PARTNERED_WITH", "CO_BID_WITH"]},
                         "$or": [{"src_key": vat}, {"dst_key": vat}],
                         "first_at": {"$gte": last_at}},
                        {"src_key": 1, "src_label": 1, "dst_key": 1,
                         "dst_label": 1, "relation": 1, "first_at": 1,
                         "_id": 0}).limit(3):
                    other = (e.get("dst_label") if e.get("src_key") == vat
                             else e.get("src_label"))
                    alerts.append(build_alert(
                        vat=vat, company=company,
                        sig={"kind": "new_partner", "severity": "info",
                             "key": f"{e.get('src_key')}:{e.get('dst_key')}",
                             "title": "🤝 Νέα συνεργασία/κοινοπραξία",
                             "detail": f"Με {str(other)[:60]} "
                                       f"({e.get('relation')})"},
                        now=now))

            # αλλαγές διοίκησης/ιδιοκτησίας (ΓΕΜΗ hash diff!)
            gemi = t.get("gemi") or {}
            if gemi.get("found") and gemi.get("persons") is not None:
                h = persons_hash(gemi.get("persons"))
                prev_h = gemi.get("persons_hash")
                if prev_h and prev_h != h:
                    alerts.append(build_alert(
                        vat=vat, company=company,
                        sig={"kind": "ownership_change", "severity": "high",
                             "key": h[:8],
                             "title": "👥 Αλλαγή διοίκησης/ιδιοκτησίας (ΓΕΜΗ)",
                             "detail": "Τα πρόσωπα της εταιρείας άλλαξαν "
                                       "από τον τελευταίο έλεγχο!"},
                        now=now))

            # sanctions transition — ΠΟΤΕ επανάληψη
            san = t.get("sanctions") or {}
            if san.get("hit") and not san.get("alerted_at"):
                entry = ((san.get("entries") or [{}])[0].get("name") or "")
                alerts.append(build_alert(
                    vat=vat, company=company,
                    sig={"kind": "sanctions_hit", "severity": "high",
                         "key": "sanctions",
                         "title": "🚫 Νέο sanctions hit",
                         "detail": f"Αντιστοίχιση: {str(entry)[:70]}"},
                    now=now))

    stats["alerts"] = len(alerts)
    stats["duration_sec"] = round(time.perf_counter() - t0, 1)
    if dry_run:
        return {**stats, "sample": alerts[:5]}

    from pymongo import UpdateOne

    if alerts:
        ops = [UpdateOne(
            {"dedup_key": a["dedup_key"]},
            {"$setOnInsert": a}, upsert=True) for a in alerts]
        res = await db[ALERTS].bulk_write(ops, ordered=False)
        stats["new_alerts"] = res.upserted_count or 0

    # hash baseline update (ΜΕΤΑ τους ελέγχους!) + alerted flags
    for t in targets:
        vat = str(t.get("vat"))
        gemi = t.get("gemi") or {}
        upd: dict[str, Any] = {}
        if gemi.get("found") and gemi.get("persons") is not None:
            upd["gemi.persons_hash"] = persons_hash(gemi.get("persons"))
        if (t.get("sanctions") or {}).get("hit"):
            upd["sanctions.alerted_at"] = now
        if upd:
            await db.market_companies.update_one({"vat": vat}, {"$set": upd})

    await db[STATE].update_one(
        {"_id": "state"},
        {"$set": {"last_at": now, "last_stats": stats}}, upsert=True)

    logger.info("portfolio sentinel: {}", stats)
    return stats


__all__ = ["assess_activity", "build_alert", "persons_hash", "run_sentinel"]
