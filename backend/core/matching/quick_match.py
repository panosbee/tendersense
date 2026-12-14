"""Stage 0 — Quick deterministic matching (ΟΛΗ η CPV οικογένεια).

Universe: όλα τα active tenders με CPV που ανήκουν στις **divisions**
(2ψήφιο) των CPV κάθε προϊόντος. Τα isupplies εξαιρούνται (μικρότερος
όγκος, χωρίς CPV) — μπαίνουν μόνο στο deep rematch.

Κανένα top-N cap: γράφονται ΟΛΑ τα ζεύγη ως `gate_status="candidate"`
με deterministic score (CPV depth + keyword + recency). Το AI gate
(Stage 2) επαληθεύει τα κορυφαία — ο χρήστης βλέπει ήδη όλη την
οικογένεια.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger
from pymongo import UpdateOne

from backend.core.matching.engine import cpv_score, keyword_score
from backend.db.mongo import get_db
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender

QUICK_FLOOR = 0.45
_EXCLUDED_SOURCES = ("isupplies", "diavgeia")
_MAX_TENDERS = 5_000


def product_divisions(product: dict[str, Any]) -> set[str]:
    """2ψήφια CPV divisions από τα CPV του προϊόντος/catalog."""
    out: set[str] = set()
    codes = list(product.get("ai_generated_cpv") or []) + \
        list(product.get("cpv_codes") or [])
    for code in codes:
        digits = "".join(ch for ch in str(code) if ch.isdigit())
        if len(digits) >= 2:
            out.add(digits[:2])
    return out


def quick_score(cpv: float, keyword: float,
                days_left: float | None) -> float:
    """Deterministic score 0..1 (floor 0.45 ώστε να είναι ορατό)."""
    recency = 0.0
    if days_left is not None:
        recency = max(0.0, min(1.0, 1.0 - days_left / 180.0))
    raw = 0.60 * cpv + 0.25 * keyword + 0.15 * recency
    return round(max(QUICK_FLOOR, min(1.0, raw)), 4)


async def quick_match_user(user_id: ObjectId) -> dict[str, Any]:
    db = get_db()
    products = [
        p async for p in db["catalogs"].find(
            {"user_id": user_id, "active": True, "deleted_at": None})
    ]
    if not products:
        return {"products": 0, "candidates": 0, "tenders": 0,
                "divisions": []}
    divisions: set[str] = set()
    for doc in products:
        divisions |= product_divisions(doc)
    if not divisions:
        return {"products": len(products), "candidates": 0, "tenders": 0,
                "divisions": []}

    now = datetime.now(timezone.utc)
    query: dict[str, Any] = {
        "status": "active",
        "deadline": {"$gte": now},
        "duplicate_of": {"$exists": False},
        "source": {"$nin": list(_EXCLUDED_SOURCES)},
        "$or": [{"cpv_codes": {"$regex": f"^{d}"}} for d in sorted(divisions)],
    }
    tenders: list[Tender] = []
    async for doc in db["tenders"].find(query).limit(_MAX_TENDERS):
        try:
            t = Tender.model_validate(doc)
        except Exception:  # noqa: BLE001
            continue
        if t.id is None or not (t.cpv_codes or []):
            continue
        tenders.append(t)
    if not tenders:
        return {"products": len(products), "candidates": 0, "tenders": 0,
                "divisions": sorted(divisions)}

    # Μην υποβιβάσεις ό,τι έχει ήδη verified.
    verified_pairs = {
        (str(r.get("tender_id")), str(r.get("product_id")))
        async for r in db["matches"].find(
            {"user_id": user_id, "gate_status": "verified"},
            {"_id": 0, "tender_id": 1, "product_id": 1})
    }

    product_models: list[CatalogProduct] = []
    for doc in products:
        try:
            product_models.append(CatalogProduct.model_validate(doc))
        except Exception:  # noqa: BLE001
            continue

    ops: list[UpdateOne] = []
    candidates = 0
    for product in product_models:
        p_divs = product_divisions(
            {"ai_generated_cpv": product.ai_generated_cpv})
        p_cpv = list(product.ai_generated_cpv or [])
        if not p_divs or product.id is None:
            continue
        for tender in tenders:
            t_digits = {
                "".join(ch for ch in str(c) if ch.isdigit())[:2]
                for c in (tender.cpv_codes or [])
            }
            if not (p_divs & t_digits):
                continue
            if (str(tender.id), str(product.id)) in verified_pairs:
                continue
            cpv, matched_codes = cpv_score(p_cpv, tender.cpv_codes)
            if cpv <= 0:
                continue
            kw, matched_kw = keyword_score(product, tender)
            days_left = None
            if tender.deadline is not None:
                days_left = max(
                    0.0, (tender.deadline - now).total_seconds() / 86400)
            score = quick_score(cpv, kw, days_left)
            breakdown = {
                "embed": 0.0, "rerank": 0.0, "ai_confidence": 0.0,
                "cpv": round(cpv, 4), "keyword": round(kw, 4),
                "semantic": 0.0, "final": score, "concept": 0.0,
                "matched_cpv_codes": matched_codes,
                "matched_keywords": matched_kw[:6],
                "matched_concepts": [],
            }
            set_doc = {
                "user_id": user_id,
                "tender_id": tender.id,
                "product_id": product.id,
                "tender_source": tender.source,
                "tender_source_id": tender.source_id,
                "tender_title": tender.title,
                "tender_authority_name": tender.authority_name,
                "tender_deadline": tender.deadline,
                "tender_published_at": tender.published_at,
                "tender_estimated_value_eur": tender.estimated_value_eur,
                "tender_url": tender.url,
                "tender_cpv_codes": list(tender.cpv_codes or []),
                "tender_authority_id": tender.authority_id,
                "tender_region": None,
                "tender_contract_type": None,
                "product_sku": product.sku,
                "product_name": product.name,
                "product_kind": product.kind,
                "score": score,
                "score_breakdown": breakdown,
                "gate_status": "candidate",
                "ai_gate_decision": None,
                "ai_gate_confidence": None,
                "ai_gate_reason": "Αναμονή AI επαλήθευσης",
                "expiry_radar_hits": [],
                "matched_at": now,
                "updated_at": now,
            }
            ops.append(UpdateOne(
                {"tender_id": tender.id, "product_id": product.id},
                {"$set": set_doc,
                 "$setOnInsert": {"user_status": "new", "user_notes": "",
                                  "created_at": now}},
                upsert=True))
            candidates += 1
            if len(ops) >= 500:
                await db["matches"].bulk_write(ops, ordered=False)
                ops = []
    if ops:
        await db["matches"].bulk_write(ops, ordered=False)

    logger.info(
        "quick match user={}: {} products · {} divisions · {} tenders · "
        "{} candidates", user_id, len(product_models), sorted(divisions),
        len(tenders), candidates)
    return {"products": len(product_models), "candidates": candidates,
            "tenders": len(tenders), "divisions": sorted(divisions)}


async def quick_match_products(user_id: ObjectId,
                               skus: list[str] | None = None
                               ) -> dict[str, Any]:
    """Quick match για συγκεκριμένα SKU (π.χ. μετά edit)."""
    if not skus:
        return await quick_match_user(user_id)
    db = get_db()
    products = [
        p async for p in db["catalogs"].find(
            {"user_id": user_id, "active": True, "deleted_at": None,
             "sku": {"$in": skus}})
    ]
    if not products:
        return {"products": 0, "candidates": 0, "tenders": 0,
                "divisions": []}
    divisions: set[str] = set()
    for doc in products:
        divisions |= product_divisions(doc)
    # Επανάχρηση του πλήρους quick (τα υπόλοιπα προϊόντα θα ξαναγραφτούν
    # idempotently — το upsert δεν διπλασιάζει).
    return await quick_match_user(user_id)
