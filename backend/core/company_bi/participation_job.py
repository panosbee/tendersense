"""Participation extraction job — budgeted, resumable, production.

Αλυσίδα: contract.refs.decision_ada → Διαύγεια detail → documentUrl →
κείμενο (PDF/HTML, OCR-aware infra) → evidence-locked εξαγωγή →
`tender_participants`. Αν το contract δεν συνδέεται με tender μας,
αποθηκεύεται κάτω από ("contract", contract_adam) με το ΑΔΑ τεκμήριο —
ώστε το competition density να χτίζεται ανεξάρτητα από το tender linkage.

ΔΕΥΤΕΡΗ ΠΗΓΗ (CO_BID volume): `awards` (Διαύγεια) με ΕΤΟΙΜΟ document_url —
αποφεύγεται το detail fetch. High-value τύποι: Β.2.1 (πρακτικά — πολλοί
συμμετέχοντες!), Δ.2.1/Δ.2.2 (κατακυρώσεις).

HARDENING: κάθε item έχει HARD timeout (ITEM_TIMEOUT_SEC) — ένα κολλημένο
PDF/LLM δεν σκοτώνει το batch (βλ. interrupted runs 6h+ στο παρελθόν!).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.core.company_bi.outcomes import _as_list

ITEM_TIMEOUT_SEC = 150
AWARD_DECISION_TYPES = ("Δ.2.1", "Δ.2.2", "Β.2.1")
PRIORITY_TERMS = ("πρακτικ", "αξιολογη", "συμμετ", "προσφορ", "επιτροπ",
                  "διαγωνισμ")


def _priority(text: str) -> int:
    low = (text or "").casefold()
    return sum(1 for term in PRIORITY_TERMS if term in low)


async def resolve_items(db: Any, limit: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = db["kimdis_contracts"].find(
        {"refs.decision_ada": {"$nin": [None, ""]}, "cancelled": False,
         "participation_extracted_at": {"$exists": False}},
        {"adam": 1, "refs": 1, "title": 1, "organization_name": 1},
    )
    async for c in cursor:
        refs = c.get("refs") or {}
        decision_ada = refs.get("decision_ada")
        if not decision_ada:
            continue
        sid = None
        notices = _as_list(refs.get("notice_adam"))
        if notices:
            sid = notices[0]
        if not sid:
            auctions = _as_list(refs.get("auction_adam"))
            if auctions:
                a = await db["kimdis_auctions"].find_one(
                    {"adam": {"$in": auctions},
                     "refs.notice_adam": {"$nin": [None, ""]}},
                    {"refs": 1})
                if a:
                    sid = (a.get("refs") or {}).get("notice_adam")
        tender = None
        if sid:
            tender = await db["tenders"].find_one(
                {"source_id": sid}, {"source": 1, "source_id": 1, "title": 1})
        items.append({
            "kind": "contract",
            "contract_adam": c.get("adam"),
            "contract_title": (c.get("title") or "")[:120],
            "authority": c.get("organization_name"),
            "decision_ada": decision_ada,
            "tender_source": (tender or {}).get("source"),
            "tender_source_id": (tender or {}).get("source_id"),
            "tender_title": (tender or {}).get("title"),
        })
        if len(items) >= max(limit * 4, limit):
            break
    items.sort(key=lambda x: -_priority((x.get("tender_title") or "") + " " + (x.get("contract_title") or "")))
    return items[:limit]


async def resolve_award_items(db: Any, limit: int) -> list[dict[str, Any]]:
    """Awards (Διαύγεια) με έτοιμο document_url — ΧΩΡΙΣ detail fetch."""
    items: list[dict[str, Any]] = []
    cursor = db["awards"].find(
        {"document_url": {"$nin": [None, ""]},
         "decision_type_uid": {"$in": list(AWARD_DECISION_TYPES)},
         "participation_extracted_at": {"$exists": False}},
        {"ada": 1, "subject": 1, "document_url": 1, "cpv": 1,
         "organization_id": 1, "decision_type_uid": 1},
    )
    async for a in cursor:
        items.append({
            "kind": "award",
            "ada": a.get("ada"),
            "document_url": a.get("document_url"),
            "subject": str(a.get("subject") or "")[:160],
            "decision_type": a.get("decision_type_uid"),
            "cpv": a.get("cpv"),
        })
        if len(items) >= max(limit * 4, limit):
            break
    items.sort(key=lambda x: -_priority(x.get("subject") or ""))
    return items[:limit]


async def process_item(db: Any, item: dict[str, Any]) -> dict[str, Any]:
    import httpx

    from backend.core.company_bi.participation import (
        extract_participants,
        save_participants,
    )
    from backend.core.crawler.diavgeia import (
        DEFAULT_HEADERS,
        DEFAULT_TIMEOUT,
        fetch_decision_detail,
    )
    from backend.core.web.local_fetch import fetch_web_text_async

    mark = {"participation_extracted_at": datetime.now(timezone.utc)}

    if item.get("kind") == "award":
        url = item.get("document_url")
        collection = db["awards"]
        marker_q = {"ada": item.get("ada")}
        source, source_id = "diavgeia_award", str(item.get("ada"))
        title = item.get("subject") or ""
    else:
        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT,
                                     headers=DEFAULT_HEADERS) as client:
            detail = await fetch_decision_detail(item["decision_ada"],
                                                 client=client)
        url = (detail or {}).get("documentUrl")
        collection = db["kimdis_contracts"]
        marker_q = {"adam": item["contract_adam"]}
        source = item.get("tender_source") or "contract"
        source_id = item.get("tender_source_id") or str(item.get("contract_adam"))
        title = (item.get("tender_title")
                 or item.get("contract_title") or "")

    if not url:
        await collection.update_one(
            marker_q,
            {"$set": {**mark, "participation_status": "no_document_url"}})
        return {"ada": item.get("decision_ada") or item.get("ada"),
                "status": "no_document_url"}
    text = await fetch_web_text_async(url)
    if not text or len(text) < 120:
        await collection.update_one(
            marker_q, {"$set": {**mark, "participation_status": "no_text"}})
        return {"ada": item.get("decision_ada") or item.get("ada"),
                "status": "no_text"}
    result = await extract_participants(text, title)
    saved = await save_participants(
        db, source, source_id, result["participants"],
        source_note=result.get("note"),
        ada=item.get("decision_ada") or item.get("ada"))
    await collection.update_one(
        marker_q,
        {"$set": {**mark, "participation_status": "ok",
                  "participation_count": len(result["participants"])}})
    return {"ada": item.get("decision_ada") or item.get("ada"),
            "status": "ok", "participants": len(result["participants"]),
            "saved_new": saved}


async def extract_batch(db: Any, limit: int) -> dict[str, int]:
    """Αwards (high-value) + contracts — με hard per-item timeout."""
    award_limit = max(0, limit // 2)
    items = await resolve_award_items(db, award_limit)
    items += await resolve_items(db, limit - len(items))
    stats = {"candidates": len(items), "ok": 0, "no_text": 0,
             "no_document_url": 0, "errors": 0, "timeouts": 0,
             "participants": 0}
    for item in items:
        try:
            out = await asyncio.wait_for(
                process_item(db, item), timeout=ITEM_TIMEOUT_SEC)
        except TimeoutError:
            stats["timeouts"] += 1
            marker = ({"ada": item.get("ada")}
                      if item.get("kind") == "award"
                      else {"adam": item.get("contract_adam")})
            coll = db["awards"] if item.get("kind") == "award" else db[
                "kimdis_contracts"]
            try:
                await coll.update_one(marker, {"$set": {
                    "participation_extracted_at": datetime.now(timezone.utc),
                    "participation_status": "timeout"}})
            except Exception:  # noqa: BLE001
                pass
            logger.warning("participation item TIMEOUT ({}s): {}",
                           ITEM_TIMEOUT_SEC,
                           item.get("ada") or item.get("contract_adam"))
            continue
        except Exception as exc:  # noqa: BLE001 — ένα item δεν ρίχνει το batch
            stats["errors"] += 1
            logger.warning("participation extract failed for {}: {}",
                           item.get("ada") or item.get("contract_adam"), exc)
            continue
        status = out.get("status")
        if status in stats:
            stats[status] += 1
        stats["participants"] += int(out.get("participants") or 0)
    logger.info("participation batch: {}", stats)
    return stats
