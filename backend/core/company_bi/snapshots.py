"""Opportunity snapshots + portfolio aggregation — το «ιστορικό» του pipeline.

- `opportunity_scores`: one row per user × tender × ημέρα (open engaged items)
- `portfolio_snapshots`: one row per user × ημέρα (συνολικά, για trend chart)
- Καθαροί helpers για exposures/σύνολα (testable), job ελαφρύ (μόνο Mongo).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.core.company_bi.economics import DEFAULT_MARGIN_PCT

SCORES = "opportunity_scores"
PORTFOLIO = "portfolio_snapshots"
OPEN_STATUSES = ("interested", "drafted", "submitted")


def aggregate_portfolio(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure: σύνολα + exposures (sector/buyer/region) από open pipeline entries."""
    open_count = len(entries)
    pipeline_value = 0.0
    expected = 0.0
    gross = 0.0
    by_sector: dict[str, float] = {}
    by_buyer: dict[str, float] = {}
    by_region: dict[str, float] = {}
    for e in entries:
        value = float(e.get("value_eur") or 0)
        exp = float(e.get("expected_eur") or 0)
        pipeline_value += value
        expected += exp
        gross += float(e.get("expected_gross_eur") or 0)
        bucket = value or exp
        sector = (e.get("sector") or "Άλλο").strip() or "Άλλο"
        buyer = (e.get("buyer") or "Άγνωστος").strip() or "Άγνωστος"
        region = (e.get("region") or "").strip()
        by_sector[sector] = by_sector.get(sector, 0.0) + bucket
        by_buyer[buyer] = by_buyer.get(buyer, 0.0) + bucket
        if region:
            by_region[region] = by_region.get(region, 0.0) + bucket

    def _top(d: dict[str, float], n: int = 8) -> list[dict[str, Any]]:
        total = sum(d.values()) or 1.0
        return [
            {"name": k, "value_eur": round(v), "share": round(v / total, 3)}
            for k, v in sorted(d.items(), key=lambda kv: -kv[1])[:n]
        ]

    return {
        "open_count": open_count,
        "pipeline_value_eur": round(pipeline_value),
        "expected_eur": round(expected),
        "expected_gross_eur": round(gross) if gross else None,
        "sector_exposure": _top(by_sector),
        "buyer_exposure": _top(by_buyer, 10),
        "region_exposure": _top(by_region, 8),
    }


def _sector_label(cpv_codes: list[str] | None) -> str:
    from backend.core.semantic.rules import infer_sector_from_cpv

    for code in (cpv_codes or []):
        sector = infer_sector_from_cpv(str(code))
        if sector:
            return sector
    return "Άλλο"


def _uid(user: Any) -> Any:
    return getattr(user, "id", None) or (user.get("_id") if isinstance(user, dict) else None)


def _econ(user: Any) -> dict[str, Any]:
    econ = getattr(user, "economics", None)
    if econ is None and isinstance(user, dict):
        econ = user.get("economics")
    return econ or {}


async def build_entries(db: Any, user: Any) -> list[dict[str, Any]]:
    """Open engaged matches → entries με αξίες/πιθανότητες/margin."""
    from backend.core.company_bi.service import pipeline

    matches = [m async for m in db["matches"].find(
        {"user_id": _uid(user), "product_deleted_at": None},
        {"user_status": 1, "score": 1, "created_at": 1, "user_feedback_at": 1,
         "tender_id": 1, "tender_title": 1, "tender_authority_name": 1,
         "tender_deadline": 1, "tender_cpv_codes": 1, "tender_source": 1,
         "tender_source_id": 1, "tender_region": 1},
    ).limit(3000)]
    open_ids = [m.get("tender_id") for m in matches
                if m.get("user_status") in OPEN_STATUSES and m.get("tender_id")]
    values: dict[str, float] = {}
    if open_ids:
        async for t in db["tenders"].find(
                {"_id": {"$in": open_ids}}, {"estimated_value_eur": 1}):
            if t.get("estimated_value_eur"):
                values[str(t["_id"])] = float(t["estimated_value_eur"])

    p = pipeline(matches, values)
    margin_pct = DEFAULT_MARGIN_PCT
    econ = _econ(user)
    try:
        if econ.get("default_margin_pct") is not None:
            margin_pct = float(econ["default_margin_pct"])
    except (TypeError, ValueError):
        pass

    entries: list[dict[str, Any]] = []
    for item in p.get("items", []):
        tid = str(item.get("tender_id") or "")
        match = next((m for m in matches if str(m.get("tender_id") or "") == tid), None)
        exp = item.get("expected_eur") or 0
        cpv_prefix = None
        for code in ((match or {}).get("tender_cpv_codes") or []):
            digits = "".join(ch for ch in str(code) if ch.isdigit())
            if len(digits) >= 2:
                cpv_prefix = digits[:2]
                break
        entries.append({
            "tender_key": f"{item.get('tender_id')}",
            "title": item.get("title"),
            "status": item.get("status"),
            "deadline": item.get("deadline"),
            "value_eur": item.get("value_eur"),
            "expected_eur": exp,
            "expected_gross_eur": round(exp * margin_pct / 100) if exp else None,
            "sector": _sector_label((match or {}).get("tender_cpv_codes")),
            "cpv_prefix": cpv_prefix,
            "buyer": (match or {}).get("tender_authority_name"),
            "region": (match or {}).get("tender_region"),
            "source": (match or {}).get("tender_source"),
            "source_id": (match or {}).get("tender_source_id"),
        })
    return entries


async def take_snapshot_for_user(db: Any, user: Any) -> dict[str, int]:
    uid = _uid(user)
    entries = await build_entries(db, user)
    now = datetime.now(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    saved = 0
    for e in entries:
        await db[SCORES].update_one(
            {"user_id": uid, "tender_key": e["tender_key"], "day": day},
            {"$set": {**e, "user_id": uid, "day": day, "ts": now}},
            upsert=True,
        )
        saved += 1
    summary = aggregate_portfolio(entries)
    await db[PORTFOLIO].update_one(
        {"user_id": uid, "day": day},
        {"$set": {"user_id": uid, "day": day, "ts": now, **summary}},
        upsert=True,
    )
    return {"open_items": saved}


async def snapshot_all(db: Any) -> dict[str, int]:
    from backend.core.billing.plans import has_feature

    total = {"users": 0, "open_items": 0}
    cursor = db["users"].find(
        {"license_status": "active", "active": {"$ne": False}},
        {"_id": 1, "plan": 1, "is_admin": 1, "role": 1, "economics": 1,
         "company_name": 1, "vat_number": 1},
    )
    async for user_doc in cursor:
        from types import SimpleNamespace

        check = SimpleNamespace(plan=user_doc.get("plan"),
                                is_admin=bool(user_doc.get("is_admin")),
                                role=user_doc.get("role"))
        if not has_feature(check, "company_bi"):
            continue
        stats = await take_snapshot_for_user(db, user_doc)
        total["users"] += 1
        total["open_items"] += stats.get("open_items", 0)
    logger.info("portfolio snapshots: {}", total)
    return total
