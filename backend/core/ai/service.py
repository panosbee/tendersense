"""AI service — orchestrates summarization and draft synthesis end-to-end."""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.ai.draft_synthesizer import synthesize_draft
from backend.core.ai.tender_summary import summarize_tender
from backend.db.mongo import get_db
from backend.db.repositories import draft_repo, match_repo, tender_repo
from backend.models.catalog import CatalogProduct
from backend.models.draft import Draft
from backend.models.match import Match
from backend.models.tender import Tender


# ── Tender summary ──────────────────────────────────────────────────────────
async def get_or_create_tender_summary(
    tender_id: str | ObjectId, *, force: bool = False
) -> dict[str, Any]:
    """Return the AI summary for a tender, generating + caching if missing."""
    db = get_db()
    if isinstance(tender_id, str):
        if not ObjectId.is_valid(tender_id):
            raise ValueError(f"Invalid tender id: {tender_id}")
        oid = ObjectId(tender_id)
    else:
        oid = tender_id

    doc = await db.tenders.find_one({"_id": oid})
    if not doc:
        raise LookupError(f"Tender {tender_id} not found")

    extra = doc.get("extra_metadata") or {}
    cached_raw = extra.get("ai_summary")
    cached = cached_raw.strip() if isinstance(cached_raw, str) else cached_raw
    if cached and not force:
        return {
            "summary": cached,
            "model": extra.get("ai_summary_model"),
            "cost_eur": extra.get("ai_summary_cost_eur", 0.0),
            "cached": True,
        }

    tender = Tender.model_validate(doc)
    result = await summarize_tender(tender)
    if not result.summary.strip():
        raise ValueError("Το AI επέστρεψε κενή σύνοψη.")

    await tender_repo.merge_extra_metadata(
        doc["source"],
        doc["source_id"],
        {
            "ai_summary": result.summary.strip(),
            "ai_summary_model": result.model,
            "ai_summary_cost_eur": result.cost_eur,
        },
    )
    return {
        "summary": result.summary.strip(),
        "model": result.model,
        "cost_eur": result.cost_eur,
        "cached": False,
    }


# ── Draft generation ────────────────────────────────────────────────────────
async def generate_draft_for_match(
    user_id: ObjectId, match_id: str, *, force: bool = False
) -> dict[str, Any]:
    """Build (or rebuild) a proposal draft for a single match."""
    db = get_db()
    if not ObjectId.is_valid(match_id):
        raise ValueError(f"Invalid match id: {match_id}")
    moid = ObjectId(match_id)

    match_doc = await db.matches.find_one({"_id": moid, "user_id": user_id})
    if not match_doc:
        raise LookupError("Match not found")

    if not force:
        existing = await draft_repo.get_by_match(user_id, moid)
        if existing:
            return existing

    tender_doc = await db.tenders.find_one({"_id": match_doc["tender_id"]})
    if not tender_doc:
        raise LookupError("Tender not found")
    product_doc = await db.catalogs.find_one({"_id": match_doc["product_id"], "deleted_at": None})
    if not product_doc:
        raise LookupError("Product not found")

    match = Match.model_validate(match_doc)
    tender = Tender.model_validate(tender_doc)
    product = CatalogProduct.model_validate(product_doc)

    # Reuse cached summary if present
    summary_text = (tender_doc.get("extra_metadata") or {}).get("ai_summary")
    if not summary_text:
        try:
            sresult = await summarize_tender(tender)
            summary_text = sresult.summary
            await tender_repo.merge_extra_metadata(
                tender.source,
                tender.source_id,
                {
                    "ai_summary": sresult.summary,
                    "ai_summary_model": sresult.model,
                    "ai_summary_cost_eur": sresult.cost_eur,
                },
            )
        except Exception as e:
            logger.warning("pre-summary failed, continuing without it: {}", e)
            summary_text = None

    result = await synthesize_draft(
        match=match, tender=tender, product=product, summary_text=summary_text
    )

    # Update match status → drafted
    await match_repo.update_user_feedback(user_id, str(moid), user_status="drafted")

    draft = Draft(
        user_id=user_id,
        match_id=moid,
        tender_id=match.tender_id,
        product_id=match.product_id,
        tender_source=tender.source,
        tender_source_id=tender.source_id,
        tender_title=tender.title,
        tender_authority_name=tender.authority_name,
        tender_deadline=tender.deadline,
        product_sku=product.sku,
        product_name=product.name,
        summary=result.summary,
        sections=result.sections,
        price=result.price,
        checklist=result.checklist,
        model_used=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cost_eur=result.cost_eur,
    )
    saved = await draft_repo.upsert_draft(draft)
    saved["gaps"] = result.gaps  # surface ad-hoc field for UI consumption
    return saved
