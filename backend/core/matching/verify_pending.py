"""Stage 1+2 — Rerank (bge-reranker) + AI verify για τα quick candidates.

1. Rerank τα κορυφαία `rerank_top` ανά προϊόν (local AI service :8310).
2. Στέλνει μόνο τα κορυφαία `ai_top` ανά προϊόν στο DeepSeek gate.
3. Ενημερώνει `gate_status`: verified / rejected (+ ai_gate_* πεδία).

Parallel products (concurrency από settings) — τα προϊόντα είναι ανεξάρτητα.
Το LLM παραμένει το ΤΕΛΙΚΟ φίλτρο κρίσης.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger
from pymongo import UpdateOne

from backend.config import get_settings
from backend.core.ai.match_gate import evaluate_match_gate_batch
from backend.core.matching.engine import score_pair
from backend.core.matching.local_reranker import rerank_auto
from backend.db.mongo import get_db
from backend.models.catalog import CatalogProduct
from backend.models.match import ScoreBreakdown
from backend.models.tender import Tender

RERANK_TOP = 80
AI_TOP = 40
_MAX_CANDIDATES = 5_000


def _product_query_text(product: CatalogProduct) -> str:
    parts = [product.name or ""]
    if product.category:
        parts.append(product.category)
    if product.ai_generated_keywords:
        parts.append(", ".join(product.ai_generated_keywords[:10]))
    if product.description:
        parts.append(product.description[:1200])
    return " | ".join(p for p in parts if p)[:4000]


def _tender_document(tender: Tender) -> str:
    parts = [tender.title or ""]
    if tender.description and tender.description != tender.title:
        parts.append(tender.description[:2000])
    return " | ".join(p for p in parts if p)[:4000]


async def _verify_one(
    db: Any,
    product: CatalogProduct,
    product_rows: list[dict[str, Any]],
    tenders: dict[Any, dict[str, Any]],
    *,
    rerank_top: int,
    ai_top: int,
    now: datetime,
) -> dict[str, int]:
    total = {"candidates": len(product_rows), "reranked": 0,
             "verified": 0, "rejected": 0, "ai_calls": 0}
    product_rows.sort(key=lambda r: -float(r.get("score") or 0))
    pool = product_rows[:max(1, rerank_top)]
    pool_tenders = [tenders[r["tender_id"]] for r in pool]

    # --- Stage 1: rerank ---
    try:
        qtext = _product_query_text(product)
        docs = [_tender_document(Tender.model_validate(t))
                for t in pool_tenders]
        ranked = await asyncio.to_thread(
            rerank_auto, query=qtext, documents=docs, top_n=len(docs))
        scores = {int(r.index): float(r.relevance_score) for r in ranked}
    except Exception as exc:  # noqa: BLE001
        logger.warning("verify_pending: rerank failed product={}: {}",
                       product.sku, exc)
        scores = {}
    if scores:
        ops = []
        for i, row in enumerate(pool):
            if i not in scores:
                continue
            row["_rerank"] = scores[i]
            ops.append(UpdateOne(
                {"_id": row["_id"]},
                {"$set": {"score_breakdown.rerank": scores[i],
                          "updated_at": now}}))
        if ops:
            await db["matches"].bulk_write(ops, ordered=False)
        total["reranked"] = len(ops)

    # --- Stage 2: AI gate (τελική κρίση) ---
    pool.sort(key=lambda r: -float(r.get("_rerank", r.get("score") or 0)))
    ai_pool = pool[:max(1, ai_top)]
    pairs: list[tuple[Tender, ScoreBreakdown]] = []
    for row in ai_pool:
        t = Tender.model_validate(tenders[row["tender_id"]])
        b = ScoreBreakdown.model_validate(row.get("score_breakdown") or {})
        b.rerank = float(row.get("_rerank", b.rerank))
        pairs.append((t, b))
    try:
        gates = await evaluate_match_gate_batch(
            product=product, candidates=pairs)
        total["ai_calls"] = 1
    except Exception as exc:  # noqa: BLE001
        logger.warning("verify_pending: AI gate failed product={}: {}",
                       product.sku, exc)
        gates = {}

    ops = []
    for row in ai_pool:
        t = tenders[row["tender_id"]]
        key = f"{t.get('source')}:{t.get('source_id')}"
        gate = gates.get(key)
        if gate is None:
            continue
        b = ScoreBreakdown.model_validate(row.get("score_breakdown") or {})
        b.rerank = float(row.get("_rerank", b.rerank))
        b.ai_confidence = float(gate.confidence or 0)
        final = score_pair(
            product, Tender.model_validate(t),
            float(b.embed or 0), float(b.rerank or 0),
            ai_confidence=float(gate.confidence or 0),
            semantic_keyword=None)
        accepted = bool(gate.accepted)
        ops.append(UpdateOne({"_id": row["_id"]}, {"$set": {
            "gate_status": "verified" if accepted else "rejected",
            "ai_gate_decision": gate.decision,
            "ai_gate_confidence": gate.confidence,
            "ai_gate_reason": gate.reason,
            "ai_gate_required_item": gate.required_item,
            "ai_gate_offered_item": gate.offered_item,
            "ai_gate_matched_concepts": gate.matched_concepts,
            "ai_gate_missing_requirements": gate.missing_requirements,
            "ai_gate_risk_level": gate.risk_level,
            "score": final.final,
            "score_breakdown": final.model_dump(),
            "updated_at": now,
        }}))
        if accepted:
            total["verified"] += 1
        else:
            total["rejected"] += 1
    if ops:
        await db["matches"].bulk_write(ops, ordered=False)
    return total


async def verify_pending_user(user_id: ObjectId, *,
                              rerank_top: int | None = None,
                              ai_top: int | None = None
                              ) -> dict[str, Any]:
    settings = get_settings()
    rerank_top = int(rerank_top or settings.match_verify_rerank_top)
    ai_top = int(ai_top or settings.match_verify_ai_top)
    concurrency = max(1, int(settings.match_verify_product_concurrency))

    db = get_db()
    rows = await db["matches"].find(
        {"user_id": user_id, "gate_status": "candidate"}
    ).limit(_MAX_CANDIDATES).to_list(_MAX_CANDIDATES)
    if not rows:
        logger.info("verify_pending user={}: no candidates", user_id)
        return {"products": 0, "candidates": 0, "reranked": 0,
                "verified": 0, "rejected": 0, "ai_calls": 0}

    tender_ids = list({r["tender_id"] for r in rows})
    product_ids = list({r["product_id"] for r in rows})
    tenders = {d["_id"]: d async for d in db["tenders"].find(
        {"_id": {"$in": tender_ids}})}
    products = {d["_id"]: d async for d in db["catalogs"].find(
        {"_id": {"$in": product_ids}})}

    by_product: dict[Any, list[dict[str, Any]]] = {}
    for row in rows:
        by_product.setdefault(row["product_id"], []).append(row)
    total_products = len(by_product)
    sem = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()
    totals = {"candidates": 0, "reranked": 0, "verified": 0, "rejected": 0,
              "ai_calls": 0, "done": 0}
    started = datetime.now(timezone.utc)

    async def _run(product_id: Any,
                   product_rows: list[dict[str, Any]]) -> None:
        pdoc = products.get(product_id)
        if not pdoc or any(tenders.get(r["tender_id"]) is None
                           for r in product_rows):
            return
        product = CatalogProduct.model_validate(pdoc)
        async with sem:
            res = await _verify_one(
                db, product, product_rows, tenders,
                rerank_top=rerank_top, ai_top=ai_top,
                now=datetime.now(timezone.utc))
        async with lock:
            for key in ("candidates", "reranked", "verified", "rejected",
                        "ai_calls"):
                totals[key] += res[key]
            totals["done"] += 1
            try:
                await db["rematch_progress"].update_one(
                    {"user_id": user_id},
                    {"$set": {
                        "total_products": total_products,
                        "current_product": product.sku,
                        "stage": "verified",
                        "matches_persisted": totals["verified"],
                        "candidates_scored": totals["candidates"],
                        "updated_at": datetime.now(timezone.utc)}},
                    upsert=True)
            except Exception:  # noqa: BLE001
                pass

    await asyncio.gather(*(
        _run(pid, prows) for pid, prows in by_product.items()
    ))

    logger.info(
        "verify_pending user={}: candidates={} reranked={} verified={} "
        "rejected={} ai_batches={} products={} concurrency={} elapsed={:.1f}s",
        user_id, totals["candidates"], totals["reranked"], totals["verified"],
        totals["rejected"], totals["ai_calls"], total_products, concurrency,
        (datetime.now(timezone.utc) - started).total_seconds())
    return {"products": total_products, "candidates": totals["candidates"],
            "reranked": totals["reranked"], "verified": totals["verified"],
            "rejected": totals["rejected"], "ai_calls": totals["ai_calls"],
            "matches_persisted": totals["verified"]}
