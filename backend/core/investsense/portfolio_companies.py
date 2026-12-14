"""💼 Χαρτοφυλάκιο — οι εταιρείες του επενδυτή σε μία οθόνη (org-scoped).

Κάθε οργανισμός προσθέτει/αφαιρεί εταιρείες: από τον γράφο ΚΗΜΔΗΣ, από τις
εισηγμένες ΧΑΑ ή από το μητρώο ΓΕΜΗ (με ΑΦΜ). Το card ενώνει Ο,ΤΙ έχουμε:
συμβάσεις, σταθμισμένη αξία, θέση γράφου, εταίρους, κυρώσεις, τιμή/απόκλιση
και intel (OSINT, cached). ΠΟΤΕ εικασίες — ό,τι δεν υπάρχει φαίνεται ως «—».
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

COLLECTION = "invest_portfolio_items"
MAX_ITEMS = 50
INTEL_TTL_SEC = 6 * 3600
INTEL_LIMIT = 300


async def resolve_company(
    db: Any, *, vat: str = "", name: str = "",
) -> dict[str, Any] | None:
    """Γράφος → εισηγμένη ΧΑΑ → ΓΕΜΗ (ΑΦΜ). Επιστρέφει {vat, name, source}."""
    from backend.core.market_graph.companies import normalize_vat

    raw = str(vat or "")
    digits = "".join(ch for ch in raw if ch.isdigit())
    v = digits if len(digits) == 9 else normalize_vat(vat)
    if v and len(v) == 9 and v.isdigit():
        mc = await db["market_companies"].find_one(
            {"vat": v}, {"name": 1})
        if mc and mc.get("name"):
            return {"vat": v, "name": str(mc["name"]), "source": "graph"}
        q = await db["market_quotes"].find_one(
            {"afm": v}, {"name": 1, "ticker": 1})
        if q and q.get("name"):
            return {"vat": v, "name": str(q["name"]), "source": "listed"}
        try:
            from backend.core.investsense.gemi import get_company_by_afm

            doc = await get_company_by_afm(v)
            if doc:
                nm = str(doc.get("coNameEl")
                         or (doc.get("coTitlesEl") or [""])[0] or "")
                if nm:
                    try:
                        from backend.core.investsense.gemi import (
                            normalize_company,
                        )

                        gemi = normalize_company(doc)
                    except Exception:  # noqa: BLE001
                        gemi = None
                    return {"vat": v, "name": nm[:160],
                            "source": "gemi", "gemi": gemi}
        except Exception as exc:  # noqa: BLE001
            logger.warning("portfolio gemi resolve skipped: %s", exc)
    return None


async def add_item(db: Any, org_id: Any, *, vat: str = "") -> dict[str, Any]:
    """Προσθήκη εταιρείας (dedupe ανά org+ΑΦΜ, όριο MAX_ITEMS)."""
    resolved = await resolve_company(db, vat=vat)
    if not resolved:
        return {"ok": False,
                "reason": ("Δεν βρέθηκε εταιρεία με αυτό το ΑΦΜ "
                           "(γράφος, εισηγμένες ή μητρώο ΓΕΜΗ).")}
    n = await db[COLLECTION].count_documents({"org_id": org_id})
    exists = await db[COLLECTION].find_one(
        {"org_id": org_id, "vat": resolved["vat"]})
    if exists is None and n >= MAX_ITEMS:
        return {"ok": False,
                "reason": f"Έχετε φτάσει το όριο των {MAX_ITEMS} εταιρειών."}
    now = datetime.now(timezone.utc)
    await db[COLLECTION].update_one(
        {"org_id": org_id, "vat": resolved["vat"]},
        {"$setOnInsert": {"org_id": org_id, "added_at": now},
         "$set": {k: resolved[k] for k in ("name", "source", "gemi")
                  if k in resolved}},
        upsert=True)
    # ΓΕΜΗ → γράφος: ακόμα κι αν η εταιρεία δεν έχει ΚΗΜΔΗΣ συμβάσεις,
    # το intel (ΚΑΔ/σκοπός/έδρα/διοίκηση) μπαίνει στον γράφο.
    try:
        gemi_info = resolved.get("gemi")
        if gemi_info:
            await db["market_companies"].update_one(
                {"vat": resolved["vat"]},
                {"$setOnInsert": {
                    "vat": resolved["vat"],
                    "name": resolved.get("name"),
                    "source": "gemi",
                    "gemi": gemi_info,
                    "n_contracts": 0,
                }},
                upsert=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("portfolio gemi→graph upsert skipped: %s", exc)
    return {"ok": True, "item": resolved}


async def remove_item(db: Any, org_id: Any, vat: str) -> bool:
    from backend.core.market_graph.companies import normalize_vat

    v = normalize_vat(vat)
    if not v:
        return False
    res = await db[COLLECTION].delete_one({"org_id": org_id, "vat": v})
    return bool(res.deleted_count)


async def _intel_cached(db: Any, name: str, vat: str) -> dict[str, Any]:
    """OSINT mentions count — cached 6h (ΠΟΤΕ δεν καθυστερεί το portfolio)."""
    key = f"portfolio_intel:{vat}"
    now = datetime.now(timezone.utc)
    try:
        doc = await db["invest_cache"].find_one({"key": key})
        exp = (doc or {}).get("expires_at")
        if exp is not None:
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp > now:
                return dict((doc or {}).get("data") or {})
    except Exception:  # noqa: BLE001
        pass
    data: dict[str, Any] = {"hits": 0, "checked": 0}
    try:
        from backend.core.investsense.company_osint import scan_company

        out = await scan_company(db, name, afm=vat,
                                 dark_limit=INTEL_LIMIT,
                                 tg_limit=INTEL_LIMIT, max_items=5)
        checked = out.get("checked") or {}
        data = {"hits": int(out.get("n_hits") or 0),
                "checked": int(checked.get("dark") or 0)
                + int(checked.get("telegram") or 0)}
    except Exception as exc:  # noqa: BLE001
        logger.warning("portfolio intel skipped: %s", exc)
    try:
        await db["invest_cache"].update_one(
            {"key": key},
            {"$set": {"key": key, "data": data,
                      "expires_at": now + timedelta(seconds=INTEL_TTL_SEC)}},
            upsert=True)
    except Exception:  # noqa: BLE001
        pass
    return data


async def get_portfolio(db: Any, org_id: Any) -> dict[str, Any]:
    """Λίστα + aggregate + πλήρες card ανά εταιρεία (batch queries!)."""
    items = await db[COLLECTION].find(
        {"org_id": org_id}).sort("added_at", 1).to_list(MAX_ITEMS)
    vats = [str(it["vat"]) for it in items]
    mcs: dict[str, dict[str, Any]] = {}
    quotes: dict[str, dict[str, Any]] = {}
    partners_n: dict[str, int] = {}
    if vats:
        async for d in db["market_companies"].find(
                {"vat": {"$in": vats}},
                {"vat": 1, "name": 1, "n_contracts": 1, "total_eur": 1,
                 "decayed_eur": 1, "n_orgs": 1, "pagerank": 1,
                 "sanctions": 1, "cpv2_name": 1, "gemi": 1,
                 "n_awards": 1, "awards_eur": 1, "source": 1}):
            mcs[str(d["vat"])] = d
        async for q in db["market_quotes"].find(
                {"afm": {"$in": vats}},
                {"afm": 1, "ticker": 1, "last_close": 1, "last_date": 1,
                 "pct_1d": 1, "pct_5d": 1, "z20": 1}):
            quotes[str(q["afm"])] = q
        async for e in db["market_graph_edges"].find(
                {"relation": {"$in": ["PARTNERED_WITH", "CO_BID_WITH"]},
                 "$or": [{"src_key": {"$in": vats}},
                         {"dst_key": {"$in": vats}}]},
                {"src_key": 1, "dst_key": 1, "_id": 0}):
            for k in (str(e.get("src_key")), str(e.get("dst_key"))):
                if k in vats:
                    partners_n[k] = partners_n.get(k, 0) + 1
    total_companies = await db["market_companies"].count_documents({})
    cards: list[dict[str, Any]] = []
    tot_contracts = 0
    tot_eur = 0.0
    tot_decayed = 0.0
    sanctions_hits = 0
    for it in items:
        v = str(it["vat"])
        mc = mcs.get(v) or {}
        q = quotes.get(v) or {}
        top_pct = None
        pr = mc.get("pagerank")
        if isinstance(pr, (int, float)) and total_companies:
            try:
                above = await db["market_companies"].count_documents(
                    {"pagerank": {"$gt": pr}})
                top_pct = max(1, round(100 * above / total_companies))
            except Exception:  # noqa: BLE001
                top_pct = None
        san = (mc.get("sanctions") or {}).get("hit")
        if san:
            sanctions_hits += 1
        nc = int(mc.get("n_contracts") or 0)
        te = float(mc.get("total_eur") or 0)
        de = float(mc.get("decayed_eur") or 0)
        tot_contracts += nc
        tot_eur += te
        tot_decayed += de
        intel = (await _intel_cached(db, str(it.get("name") or ""), v)
                 if mc else {"hits": 0, "checked": 0})
        gemi = mc.get("gemi") or it.get("gemi") or {}
        # ΓΕΜΗ enrichment για εταιρείες ΕΚΤΟΣ γράφο: το ΑΦΜ φέρνει ΚΑΔ/
        # σκοπό/έδρα/διοίκηση → intel ακόμα και χωρίς ΚΗΜΔΗΣ συμβάσεις.
        if not mc and not gemi:
            try:
                from backend.core.investsense.gemi import (
                    get_company_by_afm,
                    normalize_company,
                )

                gdoc = await get_company_by_afm(v)
                if gdoc:
                    gemi = normalize_company(gdoc)
                    await db[COLLECTION].update_one(
                        {"org_id": org_id, "vat": v},
                        {"$set": {"gemi": gemi}})
                    await db["market_companies"].update_one(
                        {"vat": v},
                        {"$setOnInsert": {
                            "vat": v,
                            "name": it.get("name") or gemi.get("name"),
                            "source": "gemi",
                            "gemi": gemi,
                            "n_contracts": 0,
                        }},
                        upsert=True)
            except Exception as exc:  # noqa: BLE001
                logger.warning("portfolio gemi enrich skipped: %s", exc)
        cards.append({
            "vat": v,
            "name": it.get("name"),
            "source": it.get("source"),
            "in_graph": bool(mc),
            "ticker": q.get("ticker"),
            "last_close": q.get("last_close"),
            "last_date": q.get("last_date"),
            "pct_1d": q.get("pct_1d"),
            "pct_5d": q.get("pct_5d"),
            "z20": q.get("z20"),
            "n_contracts": nc,
            "total_eur": te,
            "decayed_eur": de,
            "n_orgs": mc.get("n_orgs"),
            "top_pct": top_pct,
            "sector": mc.get("cpv2_name"),
            "partners_n": partners_n.get(v, 0),
            "sanctions_hit": bool(san),
            "gemi": gemi if isinstance(gemi, dict) else None,
            "gemi_status": (gemi.get("status")
                            if isinstance(gemi, dict) else None),
            "intel_hits": intel.get("hits"),
            "intel_checked": intel.get("checked"),
        })
    totals = {
        "companies": len(cards),
        "in_graph": sum(1 for c in cards if c["in_graph"]),
        "listed": sum(1 for c in cards if c["ticker"]),
        "contracts": tot_contracts,
        "total_eur": round(tot_eur, 2),
        "decayed_eur": round(tot_decayed, 2),
        "sanctions_hits": sanctions_hits,
        "intel_hits": sum(int(c["intel_hits"] or 0) for c in cards),
    }
    return {"items": cards, "totals": totals,
            "note": ("Τα μεγέθη είναι δημόσια δεδομένα (ΚΗΜΔΗΣ/ΓΕΜΗ/ΧΑΑ). "
                     "Ό,τι δεν υπάρχει φαίνεται ως «—» — καμία εικασία.")}
