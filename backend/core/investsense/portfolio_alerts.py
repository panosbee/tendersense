"""🔔 Portfolio Alerts — αλλαγές στις εταιρείες του χαρτοφυλακίου.

Deterministic diff σε κάθε sweep (6h): νέες κυρώσεις, νέες συμβάσεις,
μεγάλη κίνηση τιμής. Κάθε alert με dedup key (δεν σπαμάρει), org-scoped,
με seen/unread. Fail-honest: χωρίς δεδομένα → κανένα alert (όχι εικασία).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

ALERTS = "invest_portfolio_alerts"
STATE = "invest_portfolio_state"
MAX_ALERTS_PER_SWEEP = 200


def build_alerts(prev: dict[str, Any] | None,
                 curr: dict[str, Any]) -> list[dict[str, Any]]:
    """Pure diff prev→curr → alerts. Πρώτη φορά (prev=None) = baseline."""
    if prev is None:
        return []
    out: list[dict[str, Any]] = []
    vat = str(curr.get("vat") or "")
    name = str(curr.get("name") or vat)

    if curr.get("sanctions_hit") and not prev.get("sanctions_hit"):
        out.append({
            "type": "sanctions_new",
            "dedup_key": f"{vat}:sanctions",
            "title": "Νέο ταίριασμα κυρώσεων",
            "message": (f"Η {name} εμφανίστηκε σε λίστα κυρώσεων "
                        f"(FISMA/UN/OFAC)."),
        })

    pn = int(prev.get("n_contracts") or 0)
    cn = int(curr.get("n_contracts") or 0)
    if cn > pn:
        out.append({
            "type": "new_contracts",
            "dedup_key": f"{vat}:contracts:{cn}",
            "title": "Νέα δημόσια σύμβαση",
            "message": (f"Η {name}: +{cn - pn} σύμβαση(εις) ΚΗΜΔΗΣ "
                        f"(σύνολο {cn})."),
        })

    z = curr.get("z20")
    pz = prev.get("z20")
    day = str(curr.get("quote_date") or "")
    if z is not None and abs(float(z)) >= 2.0 \
            and (pz is None or abs(float(pz)) < 2.0):
        direction = "άνοδο" if float(z) > 0 else "πτώση"
        out.append({
            "type": "stock_move",
            "dedup_key": f"{vat}:stock:{day}",
            "title": "Ασυνήθιστη κίνηση τιμής",
            "message": (f"Η {name}: z={z} (>{'+' if float(z) > 0 else ''}"
                        f"2 τυπικές αποκλίσεις) — {direction}."),
        })
    return out


def _snapshot(mc: dict[str, Any], quote: dict[str, Any]) -> dict[str, Any]:
    return {
        "vat": str(mc.get("vat") or quote.get("afm") or ""),
        "name": mc.get("name") or quote.get("name") or "",
        "sanctions_hit": bool((mc.get("sanctions") or {}).get("hit")),
        "n_contracts": int(mc.get("n_contracts") or 0),
        "z20": quote.get("z20"),
        "quote_date": quote.get("last_date"),
    }


async def sweep_portfolio_alerts(db: Any) -> dict[str, Any]:
    """Για κάθε org: state diff → alerts (dedup) + ενημέρωση snapshot."""
    org_ids = [d["_id"] async for d in db[
        "invest_portfolio_items"].aggregate([
            {"$group": {"_id": "$org_id"}}])]
    stats = {"orgs": 0, "alerts": 0}
    for org_id in org_ids:
        stats["orgs"] += 1
        items = await db["invest_portfolio_items"].find(
            {"org_id": org_id}).to_list(50)
        vats = [str(it["vat"]) for it in items]
        if not vats:
            continue
        mcs = {str(d["vat"]): d async for d in db["market_companies"].find(
            {"vat": {"$in": vats}},
            {"vat": 1, "name": 1, "sanctions": 1, "n_contracts": 1})}
        quotes = {str(q["afm"]): q async for q in db["market_quotes"].find(
            {"afm": {"$in": vats}},
            {"afm": 1, "name": 1, "z20": 1, "last_date": 1})}
        for vat in vats:
            curr = _snapshot(mcs.get(vat) or {"vat": vat},
                             quotes.get(vat) or {})
            prev_doc = await db[STATE].find_one(
                {"org_id": org_id, "vat": vat})
            prev = None
            if prev_doc:
                prev = {k: prev_doc.get(k) for k in (
                    "sanctions_hit", "n_contracts", "z20")}
            for a in build_alerts(prev, curr):
                res = await db[ALERTS].update_one(
                    {"org_id": org_id, "dedup_key": a["dedup_key"]},
                    {"$setOnInsert": {
                        **a, "org_id": org_id, "vat": vat,
                        "created_at": datetime.now(timezone.utc),
                        "seen": False}},
                    upsert=True)
                if res.upserted_id is not None:
                    stats["alerts"] += 1
                    if stats["alerts"] >= MAX_ALERTS_PER_SWEEP:
                        return stats
            await db[STATE].update_one(
                {"org_id": org_id, "vat": vat},
                {"$set": {**curr, "org_id": org_id,
                          "updated_at": datetime.now(timezone.utc)}},
                upsert=True)
    return stats


async def list_alerts(db: Any, org_id: Any, *,
                      limit: int = 30) -> dict[str, Any]:
    rows = await db[ALERTS].find(
        {"org_id": org_id}, {"_id": 0, "org_id": 0}).sort(
        "created_at", -1).limit(
        max(1, min(limit, 100))).to_list(100)
    unread = await db[ALERTS].count_documents(
        {"org_id": org_id, "seen": False})
    for r in rows:
        if isinstance(r.get("created_at"), datetime):
            r["created_at"] = r["created_at"].isoformat()
    return {"items": rows, "unread": unread}


async def mark_seen(db: Any, org_id: Any, alert_ids: list[str] | None = None
                    ) -> int:
    q: dict[str, Any] = {"org_id": org_id, "seen": False}
    if alert_ids:
        q["dedup_key"] = {"$in": alert_ids}
    res = await db[ALERTS].update_many(
        q, {"$set": {"seen": True,
                     "seen_at": datetime.now(timezone.utc)}})
    return int(res.modified_count)
