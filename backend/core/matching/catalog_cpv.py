"""Catalog CPV enrichment — AI matching πάνω στο επίσημο CPV αρχείο.

Γεμίζει `ai_generated_cpv` για προϊόντα που δεν έχουν CPV:

1. **Από τα matches**: αν το προϊόν έχει ήδη ταιριαστεί με διαγωνισμούς,
   τα CPV των διαγωνισμών είναι η ισχυρότερη απόδειξη.
2. **AI matching**: semantic shortlist + LLM rerank (cpv_suggester) πάνω
   στο επίσημο CPV (chroma/9.454 codes). Η απόφαση είναι του AI· ο
   άνθρωπος την επιβεβαιώνει στο review flow.

Καμία keyword/regex εικασία. Αν το AI δεν προτείνει τίποτα → κενό
(abstention) και ο άνθρωπος συμπληρώνει.
"""
from __future__ import annotations

from typing import Any

from loguru import logger

from backend.db.mongo import get_db


async def catalog_cpv_backfill(user_id: Any = None, *,
                               ai_limit: int = 20) -> dict[str, Any]:
    """Γέμισε ai_generated_cpv για προϊόντα χωρίς CPV (matches + AI)."""
    db = get_db()
    q: dict[str, Any] = {
        "active": True, "deleted_at": None,
        "$or": [{"ai_generated_cpv": {"$exists": False}},
                {"ai_generated_cpv": []}, {"ai_generated_cpv": None}],
    }
    if user_id is not None:
        q["user_id"] = user_id
    products = await db["catalogs"].find(q).to_list(5000)
    logger.info("catalog cpv backfill: {} προϊόντα χωρίς CPV", len(products))

    filled = 0
    ai_pending: list[dict[str, Any]] = []
    for p in products:
        cpvs: list[str] = [str(c) for c in (p.get("ai_generated_cpv") or [])
                           if c]
        # 1. Από τα matches (πραγματικά δεδομένα — όχι εικασία)
        if not cpvs:
            sku = p.get("sku")
            if sku:
                matches = await db["matches"].find(
                    {"product_sku": sku, "tender_id": {"$exists": True}},
                    {"tender_id": 1, "_id": 0},
                ).limit(20).to_list(20)
                seen_tenders: set[str] = set()
                for m in matches:
                    tid = str(m.get("tender_id"))
                    if tid in seen_tenders:
                        continue
                    seen_tenders.add(tid)
                    try:
                        from bson import ObjectId

                        t = await db["tenders"].find_one(
                            {"_id": ObjectId(tid)}, {"cpv_codes": 1})
                    except Exception:  # noqa: BLE001
                        t = None
                    for c in (t or {}).get("cpv_codes") or []:
                        if c and c not in cpvs:
                            cpvs.append(str(c))
        if not cpvs:
            ai_pending.append(p)
            continue
        await _save_cpvs(db, p, cpvs, source="matches")
        filled += 1

    # 2. AI matching (batch) — semantic shortlist + LLM rerank
    ai_filled = 0
    if ai_pending:
        ai_filled = await _ai_fill(db, ai_pending[:max(1, ai_limit)])
        filled += ai_filled

    logger.info("catalog cpv backfill: filled={} (ai={})", filled, ai_filled)

    # Profile heal: αν γέμισαν CPV, recompute catalog_profile (roots).
    if filled:
        from bson import ObjectId
        from backend.core.ai.domain_detector import detect_catalog_domain

        seen_users: set[ObjectId] = set()
        for p in products:
            uid = p.get("user_id")
            if uid is None or uid in seen_users:
                continue
            seen_users.add(uid)
            try:
                prof = await db["catalog_profiles"].find_one(
                    {"user_id": uid})
            except Exception:  # noqa: BLE001
                prof = None
            if prof and (prof.get("cpv_roots") or []):
                continue
            try:
                await detect_catalog_domain(uid, generate_policy=False)
                logger.info("catalog cpv backfill: profile healed user={}",
                            uid)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "catalog cpv backfill: profile heal failed user={}: {}",
                    uid, exc)

    return {"products_without_cpv": len(products), "filled": filled,
            "ai_filled": ai_filled}


async def _save_cpvs(db: Any, product: dict[str, Any], cpvs: list[str],
                     *, source: str) -> None:
    from backend.core.ingestion.official_cpv import resolve_cpv

    codes = [resolve_cpv(c) for c in cpvs]
    codes = [c for c in codes if c][:10]
    if not codes:
        return
    set_doc: dict[str, Any] = {"ai_generated_cpv": codes}
    meta = product.get("ai_generation_metadata")
    if isinstance(meta, dict):
        set_doc["ai_generation_metadata.cpv_source"] = source
    else:
        set_doc["ai_generation_metadata"] = {"cpv_source": source}
    await db["catalogs"].update_one({"_id": product["_id"]},
                                    {"$set": set_doc})


async def _ai_fill(db: Any, products: list[dict[str, Any]]) -> int:
    from backend.config import get_settings
    from backend.core.ingestion.cpv_suggester import suggest_cpv
    from backend.models.catalog import ProductDraft

    drafts: list[ProductDraft] = []
    by_sku: dict[str, dict[str, Any]] = {}
    for i, p in enumerate(products, 1):
        sku = f"BACKFILL-{i:03d}"
        by_sku[sku] = p
        drafts.append(ProductDraft(
            sku=sku,
            name=str(p.get("name") or "")[:160],
            category=str(p.get("category") or "")[:120] or None,
            description=str(p.get("description") or "")[:300],
            ai_generated_keywords=[str(k) for k in
                                   (p.get("ai_generated_keywords") or [])][:8],
        ))
    try:
        res = await suggest_cpv(
            drafts, model=get_settings().llm_model_chat,
            llm_rerank=True, use_jina_rerank=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("catalog cpv backfill: AI matching failed: {}", exc)
        return 0
    enriched = {d.sku: d for d in res.enriched}
    filled = 0
    for sku, product in by_sku.items():
        draft = enriched.get(sku)
        codes = [c for c in (getattr(draft, "ai_generated_cpv", []) or [])
                 if c]
        if not codes:
            continue
        await _save_cpvs(db, product, codes, source="ai")
        filled += 1
    return filled
