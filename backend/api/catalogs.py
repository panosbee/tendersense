"""Catalog management endpoints — list / update / delete."""
from __future__ import annotations

from typing import Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.core.embeddings.catalog_indexer import index_products, remove_products
from backend.core.crawler.catalog_scan import trigger_catalog_source_scan
from backend.core.ai.domain_detector import detect_catalog_domain, DOMAIN_TAXONOMY
from backend.db.mongo import get_db
from backend.db.repositories import catalog_profile_repo, match_repo
from backend.deps import require_supplier as get_current_user
from backend.models.base import utcnow
from backend.models.catalog import CatalogProduct
from backend.models.catalog_profile import CatalogProfile
from backend.models.user import User

router = APIRouter(prefix="/api/catalogs", tags=["catalogs"])


_DOMAIN_RECOMPUTE_DEBOUNCE_SEC = 120.0
_domain_recompute_last: dict[ObjectId, float] = {}
_domain_recompute_lock: dict[ObjectId, bool] = {}


def _schedule_domain_recompute(user_id: ObjectId, reason: str) -> None:
    """Fire-and-forget recompute — με DEBOUNCE + per-user LOCK.

    Catalog mutations είναι user-facing· το LLM policy (4-6 λεπτά) πρέπει
    να γεννιέται ΜΙΑ φορά ανά «κύμα» αλλαγών — όχι μία ανά edit (races +
    διπλό κόστος). Το ντετερμινιστικό detection τρέχει πάντα.
    """
    import asyncio as _asyncio
    import time as _time

    from loguru import logger as _logger

    now = _time.monotonic()
    last = _domain_recompute_last.get(user_id, 0.0)
    if now - last < _DOMAIN_RECOMPUTE_DEBOUNCE_SEC:
        return
    _domain_recompute_last[user_id] = now
    if _domain_recompute_lock.get(user_id):
        return
    _domain_recompute_lock[user_id] = True

    async def _runner() -> None:
        try:
            await detect_catalog_domain(user_id)
        except Exception as exc:  # noqa: BLE001
            _logger.exception(
                "domain_detector: background recompute failed user={} reason={}: {}",
                user_id, reason, exc,
            )
        finally:
            _domain_recompute_lock[user_id] = False

    try:
        _asyncio.get_running_loop().create_task(_runner())
    except RuntimeError:
        # No running loop (e.g. unit test context) — run synchronously.
        _domain_recompute_lock[user_id] = False
        _asyncio.run(_runner())


class CatalogProductUpdate(BaseModel):
    name: str | None = None
    category: str | None = None
    manufacturer: str | None = None
    description: str | None = None
    technical_specs: str | None = None
    user_added_synonyms: list[str] | None = None
    user_excluded_synonyms: list[str] | None = None
    active: bool | None = None
    # Χειροκίνητη διόρθωση CPV από τον χρήστη (edit modal). Όταν δίνεται,
    # αντικαθιστά τα προτεινόμενα και επιβεβαιώνεται αυτόματα (tick).
    ai_generated_cpv: list[str] | None = None


class CatalogBulkAction(BaseModel):
    action: Literal["activate", "deactivate", "delete", "restore"]
    skus: list[str] = Field(min_length=1, max_length=2000)


class CatalogBulkResult(BaseModel):
    action: Literal["activate", "deactivate", "delete", "restore"]
    requested: int
    matched: int
    modified: int
    skus: list[str]
    missing_skus: list[str] = Field(default_factory=list)


def _unique_skus(skus: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for sku in skus:
        normalized = sku.strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
    return out


def _not_deleted_query(query: dict) -> dict:
    return {**query, "deleted_at": None}


@router.get("", response_model=list[CatalogProduct])
async def list_products(
    user: User = Depends(get_current_user),
    active_only: bool = Query(True),
    include_deleted: bool = Query(False),
    limit: int = Query(500, le=2000),
) -> list[CatalogProduct]:
    db = get_db()
    q: dict = {"user_id": user.id}
    if active_only:
        q["active"] = True
    if not include_deleted:
        q = _not_deleted_query(q)
    cursor = db.catalogs.find(q).sort("updated_at", -1).limit(limit)
    return [CatalogProduct(**doc) async for doc in cursor]


class CatalogProfileResponse(BaseModel):
    profile: CatalogProfile | None
    domain_taxonomy: dict[str, str] = Field(
        default_factory=lambda: {slug: display for slug, (display, _roots) in DOMAIN_TAXONOMY.items()}
    )


@router.get("/profile", response_model=CatalogProfileResponse)
async def get_catalog_profile(
    user: User = Depends(get_current_user),
) -> CatalogProfileResponse:
    profile = await catalog_profile_repo.get_profile(user.id)
    return CatalogProfileResponse(profile=profile)


@router.post("/profile/recompute", response_model=CatalogProfileResponse)
async def recompute_catalog_profile(
    user: User = Depends(get_current_user),
) -> CatalogProfileResponse:
    # Το ντετερμινιστικό detection είναι άμεσο — το LLM domain policy όμως
    # κρατάει λεπτά. Επιστρέφουμε το profile με το γρήγορο κομμάτι και το
    # policy το ανανεώνουμε ΣΤΟ BACKGROUND (αλλιώς το κουμπί κολλάει).
    detection = await detect_catalog_domain(user.id, generate_policy=False)
    if detection.profile.product_count:
        async def _policy_task() -> None:
            try:
                from backend.core.ai.domain_policy import ensure_catalog_domain_policy
                await ensure_catalog_domain_policy(
                    user_id=user.id,
                    profile=detection.profile,
                    force=True,
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("recompute profile: domain policy failed user={}: {}", user.id, exc)

        asyncio.create_task(_policy_task())
    return CatalogProfileResponse(profile=detection.profile)


class ManualRootsPayload(BaseModel):
    roots: list[str] = Field(default_factory=list)


@router.get("/profile/roots")
async def get_manual_roots(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Οι ομάδες ΚΗΜΔΗΣ (CPV roots) του χρήστη — χειροκίνητες ή αυτόματες."""
    profile = await catalog_profile_repo.get_profile(user.id)
    return {
        "manual": profile.manual_cpv_roots if profile else [],
        "effective": profile.cpv_roots if profile else [],
        "source": "manual" if (profile and profile.manual_cpv_roots) else "auto",
    }


@router.put("/profile/roots")
async def set_manual_roots(
    payload: ManualRootsPayload,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Ο χρήστης διαλέγει ρητά τις ομάδες ΚΗΜΔΗΣ που τον ενδιαφέρουν.

    Κενή λίστα = επιστροφή στο αυτόματο detection. Μετά την αποθήκευση
    τρέχει re-match στο background ώστε τα αποτελέσματα να συμμορφωθούν.
    """
    clean: list[str] = []
    for raw in payload.roots:
        digits = "".join(ch for ch in str(raw) if ch.isdigit())
        if len(digits) >= 2:
            root = digits[:2]
            if root not in clean:
                clean.append(root)
    profile = await catalog_profile_repo.get_profile(user.id)
    if profile:
        profile.manual_cpv_roots = clean
        await catalog_profile_repo.upsert_profile(profile)
    else:
        from backend.models.catalog_profile import CatalogProfile

        await catalog_profile_repo.upsert_profile(
            CatalogProfile(user_id=user.id, manual_cpv_roots=clean)
        )
    if clean:
        import asyncio as _asyncio

        # Rematch → ουρά (dedicated heavy worker, ωράριο 06:00-15:00, parallel).
        # ΠΟΤΕ in-process στο web: λιμοκτονούσε το LLM semaphore/UI.
        from backend.core.matching.rematch_queue import enqueue_rematch

        _asyncio.create_task(enqueue_rematch(user.id, reason="catalog_change"))
    return {"manual": clean, "source": "manual" if clean else "auto"}


@router.post("/bulk", response_model=CatalogBulkResult)
async def bulk_action(
    payload: CatalogBulkAction,
    user: User = Depends(get_current_user),
) -> CatalogBulkResult:
    skus = _unique_skus(payload.skus)
    if not skus:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No products selected")

    db = get_db()
    existing_query: dict = {"user_id": user.id, "sku": {"$in": skus}}
    if payload.action != "restore":
        existing_query = _not_deleted_query(existing_query)
    else:
        existing_query["deleted_at"] = {"$ne": None}
    existing_docs = [doc async for doc in db.catalogs.find(existing_query, {"sku": 1})]
    existing = [doc["sku"] for doc in existing_docs]
    existing_product_ids = [doc["_id"] for doc in existing_docs if isinstance(doc.get("_id"), ObjectId)]
    existing_set = set(existing)
    missing = [sku for sku in skus if sku not in existing_set]

    if not existing:
        return CatalogBulkResult(
            action=payload.action,
            requested=len(skus),
            matched=0,
            modified=0,
            skus=[],
            missing_skus=missing,
        )

    if payload.action == "delete":
        now = utcnow()
        result = await db.catalogs.update_many(
            _not_deleted_query({"user_id": user.id, "sku": {"$in": existing}}),
            {"$set": {"active": False, "deleted_at": now, "updated_at": now}},
        )
        remove_products(str(user.id), existing)
        await match_repo.mark_products_deleted(user.id, existing_product_ids, now)
        modified = result.modified_count
        _schedule_domain_recompute(user.id, "catalog_bulk_delete")
    elif payload.action == "restore":
        now = utcnow()
        result = await db.catalogs.update_many(
            {"user_id": user.id, "sku": {"$in": existing}, "deleted_at": {"$ne": None}},
            {"$set": {"active": True, "updated_at": now}, "$unset": {"deleted_at": ""}},
        )
        restored = [
            CatalogProduct.model_validate(doc)
            async for doc in db.catalogs.find({"user_id": user.id, "sku": {"$in": existing}})
        ]
        await match_repo.restore_products(user.id, [p.id for p in restored if p.id is not None])
        if restored:
            await index_products(str(user.id), restored)
        modified = result.modified_count
        _schedule_domain_recompute(user.id, "catalog_bulk_restore")
        trigger_catalog_source_scan(
            user.id,
            reason="catalog_bulk_restore",
            include_sources=True,
            include_rematch=True,
        )
    else:
        active = payload.action == "activate"
        result = await db.catalogs.update_many(
            {"user_id": user.id, "sku": {"$in": existing}},
            {"$set": {"active": active, "updated_at": utcnow()}},
        )
        modified = result.modified_count
        _schedule_domain_recompute(user.id, f"catalog_bulk_{payload.action}")
        if active and existing:
            # Targeted rematch μόνο για τα συγκεκριμένα SKU
            trigger_catalog_source_scan(
                user.id,
                reason="catalog_bulk_activate",
                include_sources=False,
                include_rematch=True,
                rematch_skus=existing,
            )

    return CatalogBulkResult(
        action=payload.action,
        requested=len(skus),
        matched=len(existing),
        modified=modified,
        skus=existing,
        missing_skus=missing,
    )


@router.patch("/{sku:path}", response_model=CatalogProduct)
async def update_product(
    sku: str,
    payload: CatalogProductUpdate,
    user: User = Depends(get_current_user),
) -> CatalogProduct:
    db = get_db()
    doc = await db.catalogs.find_one(_not_deleted_query({"user_id": user.id, "sku": sku}))
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")

    product = CatalogProduct(**doc)
    updates = payload.model_dump(exclude_unset=True)
    if "ai_generated_cpv" in updates:
        from backend.core.ingestion.cpv_suggester import sanitize_cpv_codes

        cleaned = sanitize_cpv_codes(list(updates["ai_generated_cpv"] or []))
        if not cleaned:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Τα CPV πρέπει να είναι 8ψήφιοι κωδικοί (π.χ. 72267000, 48000000)")
        updates["ai_generated_cpv"] = cleaned
        # Χειροκίνητη διόρθωση = επιβεβαίωση χρήστη (auto-tick)
        updates["cpv_confirmed_at"] = utcnow()
    for k, v in updates.items():
        setattr(product, k, v)
    product.effective_synonyms = product.compute_effective_synonyms()
    product.updated_at = utcnow()

    await db.catalogs.update_one(
        {"_id": product.id},
        {"$set": product.to_mongo()},
    )
    # Re-index since text-relevant fields might have changed
    try:
        await index_products(str(user.id), [product])
    except Exception:
        pass
    _schedule_domain_recompute(user.id, "catalog_product_updated")
    if product.active:
        # Targeted rematch: ΜΟΝΟ το προϊόν που άλλαξε (όχι πλήρες re-score
        # του καταλόγου, όχι crawl πηγών σε κάθε edit).
        trigger_catalog_source_scan(
            user.id,
            reason="catalog_product_updated",
            include_sources=False,
            include_rematch=True,
            rematch_skus=[sku],
        )
    return product


@router.delete("/{sku:path}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_product(
    sku: str,
    user: User = Depends(get_current_user),
) -> Response:
    db = get_db()
    now = utcnow()
    doc = await db.catalogs.find_one(_not_deleted_query({"user_id": user.id, "sku": sku}), {"_id": 1})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    res = await db.catalogs.update_one(
        _not_deleted_query({"user_id": user.id, "sku": sku}),
        {"$set": {"active": False, "deleted_at": now, "updated_at": now}},
    )
    if res.matched_count == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    remove_products(str(user.id), [sku])
    product_id = doc.get("_id")
    if isinstance(product_id, ObjectId):
        await match_repo.mark_products_deleted(user.id, [product_id], now)
    _schedule_domain_recompute(user.id, "catalog_product_deleted")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class CPVConfirmPayload(BaseModel):
    confirmed: bool


@router.post("/{sku:path}/cpv-confirm", response_model=CatalogProduct)
async def confirm_product_cpv(
    sku: str,
    payload: CPVConfirmPayload,
    user: User = Depends(get_current_user),
) -> CatalogProduct:
    """✓ CPV tick καταλόγου.

    - confirmed=True: ο χρήστης συμφωνεί με τα προτεινόμενα CPV
      (καταγράφεται cpv_confirmed_at — εμπιστοσύνη, όχι αλλαγή βαρών).
    - confirmed=False (untick): ο χρήστης διαφωνεί → ο suggester ξανατρέχει
      για ΑΥΤΟ το προϊόν και τα CPV ενημερώνονται. ΟΧΙ υποχρεωτικό.
    """
    db = get_db()
    doc = await db.catalogs.find_one(
        _not_deleted_query({"user_id": user.id, "sku": sku}))
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")

    if payload.confirmed:
        await db.catalogs.update_one(
            {"_id": doc["_id"]},
            {"$set": {"cpv_confirmed_at": utcnow(), "updated_at": utcnow()}})
    else:
        from backend.core.ingestion.cpv_suggester import suggest_cpv
        from backend.models.catalog import ProductDraft

        draft = ProductDraft(
            sku=doc["sku"],
            name=doc.get("name") or "",
            category=doc.get("category"),
            description=doc.get("description") or "",
            technical_specs=(doc.get("technical_specs") or "")[:500],
            ai_generated_synonyms=list(doc.get("ai_generated_synonyms") or []),
            ai_generated_keywords=list(doc.get("ai_generated_keywords") or []),
        )
        result = await suggest_cpv(
            [draft],
            model=get_settings().llm_model_chat,
            llm_rerank=True,
            use_jina_rerank=False,
        )
        new_cpv = list((result.enriched[0].ai_generated_cpv if result.enriched else None) or [])
        await db.catalogs.update_one(
            {"_id": doc["_id"]},
            {"$set": {"ai_generated_cpv": new_cpv,
                      "cpv_confirmed_at": None, "updated_at": utcnow()}})

    refreshed = await db.catalogs.find_one({"_id": doc["_id"]})
    _schedule_domain_recompute(user.id, "catalog_cpv_confirm")
    return CatalogProduct(**refreshed)


@router.post("/{sku:path}/restore", response_model=CatalogProduct)
async def restore_product(
    sku: str,
    user: User = Depends(get_current_user),
) -> CatalogProduct:
    db = get_db()
    now = utcnow()
    res = await db.catalogs.update_one(
        {"user_id": user.id, "sku": sku, "deleted_at": {"$ne": None}},
        {"$set": {"active": True, "updated_at": now}, "$unset": {"deleted_at": ""}},
    )
    if res.matched_count == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deleted product not found")
    doc = await db.catalogs.find_one({"user_id": user.id, "sku": sku})
    product = CatalogProduct.model_validate(doc)
    if product.id is not None:
        await match_repo.restore_products(user.id, [product.id])
    try:
        await index_products(str(user.id), [product])
    except Exception:
        pass
    _schedule_domain_recompute(user.id, "catalog_product_restored")
    trigger_catalog_source_scan(
        user.id,
        reason="catalog_product_restored",
        include_sources=True,
        include_rematch=True,
    )
    return product
