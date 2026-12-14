"""Company BI Phase 2 — AFM join με ΚΗΜΔΗΣ: το ΠΡΑΓΜΑΤΙΚΟ ιστορικό νικών.

Δεδομένα: `kimdis_contracts` (606k συμβάσεις, indexed σε contractors.vat_number
και objects.cpvs). Καθαροί helpers + async loader.

Ορισμοί:
- discount = 1 - contract_budget / budget (όταν και τα δύο > 0, clamp 0..1)
- market context = συμβάσεις στα top CPV του χρήστη, τελευταίοι 24 μήνες
- share = αξία ανταγωνιστή / συνολική αξία αγοράς στο ίδιο πλαίσιο
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

MARKET_WINDOW_MONTHS = 24
MAX_OWN_CONTRACTS = 2000
MAX_MARKET_SAMPLE = 20000
TOP_PREFIXES = 6


def cpv_prefix(code: str | None) -> str | None:
    if not code:
        return None
    digits = "".join(ch for ch in str(code) if ch.isdigit())
    return digits[:5] or None


def discount_value(budget: Any, contract_budget: Any) -> float | None:
    try:
        b = float(budget)
        cb = float(contract_budget)
    except (TypeError, ValueError):
        return None
    if b <= 0 or cb <= 0:
        return None
    d = 1 - cb / b
    if d < 0 or d > 1:
        return None
    return round(d, 4)


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    pos = (len(ordered) - 1) * q
    lower, upper = int(pos), min(int(pos) + 1, len(ordered) - 1)
    frac = pos - lower
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * frac, 3)


def _value_of(doc: dict[str, Any]) -> float:
    for key in ("contract_budget", "total_cost_without_vat", "budget", "total_cost_with_vat"):
        v = doc.get(key)
        try:
            if v is not None and float(v) > 0:
                return float(v)
        except (TypeError, ValueError):
            continue
    return 0.0


def _date_of(doc: dict[str, Any]) -> datetime | None:
    for key in ("contract_signed_date", "submission_date", "start_date"):
        v = doc.get(key)
        if isinstance(v, datetime):
            return v
    return None


def aggregate_own(contracts: list[dict[str, Any]]) -> dict[str, Any]:
    by_year: dict[int, dict[str, float]] = {}
    authorities: dict[str, dict[str, float]] = {}
    prefixes: dict[str, int] = {}
    discounts: list[float] = []
    total_value = 0.0
    for c in contracts:
        value = _value_of(c)
        total_value += value
        dt = _date_of(c)
        if dt:
            slot = by_year.setdefault(dt.year, {"count": 0, "value": 0.0})
            slot["count"] += 1
            slot["value"] += value
        org = (c.get("organization_name") or "Άγνωστος").strip() or "Άγνωστος"
        slot_a = authorities.setdefault(org, {"count": 0, "value": 0.0})
        slot_a["count"] += 1
        slot_a["value"] += value
        seen: set[str] = set()
        for obj in c.get("objects") or []:
            for code in obj.get("cpvs") or []:
                p = cpv_prefix(code)
                if p and p not in seen:
                    seen.add(p)
                    prefixes[p] = prefixes.get(p, 0) + 1
        d = discount_value(c.get("budget"), c.get("contract_budget"))
        if d is not None:
            discounts.append(d)
    top_auth = sorted(authorities.items(), key=lambda kv: (-kv[1]["count"], -kv[1]["value"]))
    top_pref = sorted(prefixes.items(), key=lambda kv: -kv[1])
    return {
        "total_contracts": len(contracts),
        "total_value_eur": round(total_value),
        "by_year": [
            {"year": y, "count": int(v["count"]), "value_eur": round(v["value"])}
            for y, v in sorted(by_year.items())
        ],
        "top_authorities": [
            {"name": name, "contracts": int(v["count"]), "value_eur": round(v["value"])}
            for name, v in top_auth[:8]
        ],
        "top_cpvs": [{"prefix": p, "contracts": n} for p, n in top_pref[:TOP_PREFIXES]],
        "own_discount_avg": round(sum(discounts) / len(discounts), 3) if discounts else None,
        "own_discount_median": percentile(discounts, 0.5),
        "discount_sample": len(discounts),
    }


def market_context(
    market_docs: list[dict[str, Any]],
    competitor_rows: list[dict[str, Any]],
    *,
    own_vat: str,
) -> dict[str, Any]:
    discounts: list[float] = []
    for d in market_docs:
        disc = discount_value(d.get("budget"), d.get("contract_budget"))
        if disc is not None:
            discounts.append(disc)
    total_market = sum(float(r.get("value_eur") or 0) for r in competitor_rows)
    competitors = []
    for r in competitor_rows:
        vat = str(r.get("vat") or "")
        if vat and vat == own_vat:
            continue
        value = float(r.get("value_eur") or 0)
        competitors.append({
            "name": r.get("name") or "—",
            "vat": vat,
            "contracts": int(r.get("contracts") or 0),
            "value_eur": round(value),
            "share": round(value / total_market, 3) if total_market else None,
        })
    competitors.sort(key=lambda c: -c["value_eur"])
    return {
        "market_p25": percentile(discounts, 0.25),
        "market_p50": percentile(discounts, 0.5),
        "market_p75": percentile(discounts, 0.75),
        "market_discount_sample": len(discounts),
        "competitors": competitors[:8],
    }


async def load_awards(db: Any, vat: str | None) -> dict[str, Any]:
    """Φορτώνει το ιστορικό νικών + market context για το ΑΦΜ του χρήστη."""
    now = datetime.now(timezone.utc)
    if not vat:
        return {"found": False, "reason": "no_vat"}

    own = [c async for c in db["kimdis_contracts"].find(
        {"contractors.vat_number": vat, "cancelled": False},
        {"adam": 1, "title": 1, "budget": 1, "contract_budget": 1,
         "total_cost_without_vat": 1, "total_cost_with_vat": 1,
         "contract_signed_date": 1, "submission_date": 1, "start_date": 1,
         "end_date": 1, "computed_expiry": 1, "no_end_date": 1,
         "organization_name": 1, "organization_vat": 1, "objects": 1},
    ).limit(MAX_OWN_CONTRACTS)]
    if not own:
        return {"found": False, "reason": "no_contracts", "vat": vat}

    own_stats = aggregate_own(own)

    # Ανανεώσεις: τα ΔΙΚΑ ΤΟΥ συμβόλαια που λήγουν στους επόμενους 12 μήνες
    renewals: list[dict[str, Any]] = []
    horizon = now + timedelta(days=365)
    for c in own:
        end = c.get("computed_expiry") or c.get("end_date")
        if not isinstance(end, datetime) or c.get("no_end_date"):
            continue
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        if now <= end <= horizon:
            renewals.append({
                "adam": c.get("adam"),
                "title": (c.get("title") or "")[:120],
                "authority": c.get("organization_name"),
                "end_date": end.isoformat(),
                "days_left": (end - now).days,
                "value_eur": round(_value_of(c)),
            })
    renewals.sort(key=lambda r: r["days_left"])

    # Market context στα top CPV του (24 μήνες, indexed prefix regex)
    prefixes = [p["prefix"] for p in own_stats["top_cpvs"]]
    market_payload: dict[str, Any] = {
        "market_p25": None, "market_p50": None, "market_p75": None,
        "market_discount_sample": 0, "competitors": [],
    }
    if prefixes:
        cutoff = now - timedelta(days=30 * MARKET_WINDOW_MONTHS)
        cpv_match = {"$or": [{"objects.cpvs": {"$regex": f"^{p}"}} for p in prefixes]}
        base = {"cancelled": False, "contract_signed_date": {"$gte": cutoff}, **cpv_match}
        docs = [d async for d in db["kimdis_contracts"].find(
            base, {"budget": 1, "contract_budget": 1}).limit(MAX_MARKET_SAMPLE)]
        comp_rows: list[dict[str, Any]] = []
        async for row in db["kimdis_contracts"].aggregate([
            {"$match": base},
            {"$unwind": "$contractors"},
            {"$group": {
                "_id": {"vat": "$contractors.vat_number", "name": "$contractors.name"},
                "contracts": {"$sum": 1},
                "value_eur": {"$sum": {
                    "$cond": [{"$gt": [{"$ifNull": ["$contract_budget", 0]}, 0]},
                              "$contract_budget", {"$ifNull": ["$total_cost_without_vat", 0]}]}},
            }},
            {"$sort": {"value_eur": -1}},
            {"$limit": 40},
        ]):
            key = row.get("_id") or {}
            comp_rows.append({
                "vat": key.get("vat"), "name": key.get("name"),
                "contracts": row.get("contracts"), "value_eur": row.get("value_eur"),
            })
        market_payload = market_context(docs, comp_rows, own_vat=vat)
        logger.info(
            "company-bi awards: vat={} own={} market_sample={} competitors={}",
            vat, len(own), len(docs), len(comp_rows),
        )

    return {
        "found": True,
        "vat": vat,
        "truncated": len(own) >= MAX_OWN_CONTRACTS,
        "generated_at": now.isoformat(),
        **own_stats,
        **market_payload,
        "renewals": renewals[:30],
    }
