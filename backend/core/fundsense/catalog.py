"""FundSense catalog — ανάγνωση του ΙΔΙΟΚΤΗΤΟΥ corpus (fs_ συλλογές).

Δεν διαβάζει funding_calls/projects του TenderSense: μόνο fs_opportunities
(EU F&T + ΕΛΙΔΕΚ) και fs_funded_projects (CORDIS). Pure helpers για tests +
async loaders για τα endpoints.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

OPPORTUNITIES = "fs_opportunities"
FUNDED = "fs_funded_projects"

_URGENCY_RANK = {"expiring": 0, "open": 1, "forecast": 2, "unknown": 3,
                 "closed": 4}


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def opportunity_row(doc: dict[str, Any], now: datetime) -> dict[str, Any]:
    deadline = _as_utc(doc.get("deadline"))
    days_left = (deadline - now).days if deadline else None
    status = str(doc.get("call_status") or "unknown")
    # Defense-in-depth: αν ο reconciler δεν έχει περάσει ακόμα, μια ληγμένη
    # «open» ευκαιρία ΠΟΤΕ δεν εμφανίζεται ως ανοιχτή.
    if status == "open" and days_left is not None and days_left < 0:
        status = "closed"
    if status == "open" and days_left is not None and 0 <= days_left <= 14:
        urgency = "expiring"
    else:
        urgency = status
    return {
        "id": str(doc.get("_id") or doc.get("source_id")),
        "source": doc.get("source"),
        "source_id": doc.get("source_id"),
        "title": doc.get("title") or "—",
        "program": doc.get("program"),
        "topic": doc.get("topic"),
        "url": doc.get("source_url"),
        "status": status,
        "urgency": urgency,
        "deadline": deadline.date().isoformat() if deadline else None,
        "days_left": days_left,
        "budget_eur": doc.get("budget_eur"),
        "region": doc.get("region"),
    }


def sort_opportunities(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (
        _URGENCY_RANK.get(str(r.get("urgency")), 5),
        r.get("days_left") if r.get("days_left") is not None else 10**6,
    ))


def funded_row(doc: dict[str, Any]) -> dict[str, Any]:
    start = _as_utc(doc.get("start_date"))
    end = _as_utc(doc.get("end_date"))
    return {
        "id": str(doc.get("_id") or doc.get("source_id")),
        "source_id": doc.get("source_id"),
        "title": doc.get("title") or "—",
        "acronym": doc.get("acronym"),
        "status": doc.get("status"),
        "start_date": start.date().isoformat() if start else None,
        "end_date": end.date().isoformat() if end else None,
        "ec_contribution_eur": doc.get("ec_contribution_eur"),
        "total_cost_eur": doc.get("total_cost_eur"),
        "keywords": list(doc.get("keywords") or [])[:6],
        "url": doc.get("source_url"),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_status: dict[str, int] = {}
    for row in rows:
        key = str(row.get("status") or "unknown")
        by_status[key] = by_status.get(key, 0) + 1
    return {
        "total": len(rows),
        "by_status": by_status,
        "expiring": sum(1 for r in rows if r.get("urgency") == "expiring"),
        "open": by_status.get("open", 0),
        "forecast": by_status.get("forecast", 0),
        "with_budget": sum(1 for r in rows if r.get("budget_eur")),
    }


_METHOD = {
    "el": {
        "opportunities": (
            "FundSense corpus (fs_opportunities): EU Funding & Tenders "
            "(ανοιχτά/επικείμενα topics, en) + ΕΛΙΔΕΚ. Ενημερώνεται αυτόματα "
            "ανά 6 ώρες από τους source adapters."),
        "opportunities_relevant": (
            " Φίλτρο «σχετικές»: deterministic ταξινομία τίτλου ↔ κλάδοι "
            "προφίλ, με abstention."),
        "funded": (
            "Χρηματοδοτημένα έργα ΕΕ από CORDIS (fs_funded_projects) — ποιος "
            "πήρε χρηματοδότηση, με τι ποσό και πότε."),
    },
    "en": {
        "opportunities": (
            "FundSense corpus (fs_opportunities): EU Funding & Tenders "
            "(open/upcoming topics, English) + ELIDEK. Refreshed automatically "
            "every 6 hours by the source adapters."),
        "opportunities_relevant": (
            " “Relevant” filter: deterministic taxonomy of the title against "
            "the profile's sectors, with abstention."),
        "funded": (
            "EU-funded projects from CORDIS (fs_funded_projects) — who "
            "received funding, how much and when."),
    },
}


def _method(lang: str, key: str) -> str:
    return _METHOD.get(lang, _METHOD["el"])[key]


async def load_opportunities(
    db: Any, *, status: str | None = None, only_open: bool = True,
    min_amount: float | None = None, source: str | None = None,
    search: str | None = None, limit: int = 200,
    twin: dict[str, Any] | None = None, relevant_only: bool = False,
    lang: str = "el",
) -> dict[str, Any]:
    import re

    query: dict[str, Any] = {}
    if status:
        query["call_status"] = status
    elif only_open:
        query["call_status"] = {"$in": ["open", "forecast"]}
    if source:
        query["source"] = source
    if min_amount:
        query["budget_eur"] = {"$gte": min_amount}
    if search:
        query["title"] = {"$regex": re.escape(search), "$options": "i"}

    now = datetime.now(timezone.utc)
    docs = [d async for d in db[OPPORTUNITIES].find(query).limit(2000)]
    rows = sort_opportunities([opportunity_row(d, now) for d in docs])

    fit_stats = None
    if twin is not None:
        from backend.core.fundsense.eligibility import evaluate_fs_row

        fit_stats = {"match": 0, "unknown": 0, "mismatch": 0}
        for row in rows:
            fit = evaluate_fs_row(row, twin)
            row["fit"] = fit
            fit_stats[fit["verdict"]] += 1
        if relevant_only:
            rows = [r for r in rows if r["fit"]["verdict"] == "match"]

    stats = summarize(rows)
    if fit_stats is not None:
        stats["fit"] = fit_stats
    methodology = _method(lang, "opportunities")
    if twin is not None:
        methodology += _method(lang, "opportunities_relevant")
    return {
        "rows": rows[:limit],
        "stats": stats,
        "generated_at": now.isoformat(),
        "methodology": methodology,
    }


async def load_funded(
    db: Any, *, search: str | None = None, limit: int = 200,
    lang: str = "el",
) -> dict[str, Any]:
    import re

    query: dict[str, Any] = {}
    if search:
        query["$or"] = [
            {"title": {"$regex": re.escape(search), "$options": "i"}},
            {"acronym": {"$regex": re.escape(search), "$options": "i"}},
        ]
    docs = [d async for d in db[FUNDED].find(query)
            .sort("start_date", -1).limit(limit)]
    rows = [funded_row(d) for d in docs]
    total_ec = sum(r["ec_contribution_eur"] or 0 for r in rows)
    return {
        "rows": rows,
        "stats": {"total": len(rows), "total_ec_eur": round(total_ec, 2)},
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "methodology": _method(lang, "funded"),
    }


async def load_overview(db: Any) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    opps = [d async for d in db[OPPORTUNITIES].find(
        {"call_status": {"$in": ["open", "forecast"]}})]
    rows = [opportunity_row(d, now) for d in opps]
    upcoming = sort_opportunities(
        [r for r in rows if r.get("deadline") and (r.get("days_left") or 0) >= 0]
    )[:5]
    funded_count = await db[FUNDED].count_documents({})
    funded_recent = [d async for d in db[FUNDED].find({})
                     .sort("start_date", -1).limit(5)]
    agg = [r async for r in db[FUNDED].aggregate([
        {"$group": {"_id": None, "total": {"$sum": "$ec_contribution_eur"}}}])]
    total_ec = round(float((agg[0]["total"] if agg else 0) or 0), 2)
    return {
        "opportunities": summarize(rows),
        "funded": {"total": funded_count, "total_ec_eur": total_ec,
                   "recent": [funded_row(d) for d in funded_recent]},
        "upcoming": upcoming,
        "generated_at": now.isoformat(),
    }
