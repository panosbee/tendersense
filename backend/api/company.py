"""Company lookup API — ΓΕΜΗ Open Data (εταιρικά στοιχεία για χρήστες/agents).

GET  /api/company?afm=...    → πλήρες προφίλ (αν βρεθεί)
GET  /api/company?name=...   → λίστα αποτελεσμάτων (≥3 χαρακτήρες)
GET  /api/company/card       → company card (discovery: τζίρος/ISO/έργα + ΠΗΓΕΣ)
POST /api/company/discover   → τρέχει την αλυσίδα (ΑΦΜ ή users.vat_number)
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.core.investsense import gemi
from backend.deps import require_active_license
from backend.models.user import User

router = APIRouter(prefix="/api", tags=["company"])


class DiscoverPayload(BaseModel):
    afm: str | None = Field(default=None, max_length=20)
    force: bool = False


@router.get("/company/card")
async def company_card(
    user: User = Depends(require_active_license),
):
    """Company card — «ποιος είσαι» (ΓΕΜΗ + web + ΠΗΓΕΣ). Χωρίς discovery."""
    from backend.core.company_bi.discovery import get_card
    from backend.core.company_bi.vat_flow import resolve_user_vat
    from backend.db.mongo import get_db

    db = get_db()
    vat = await resolve_user_vat(db, user)
    if not vat:
        return {"found": False, "needs_afm": True}
    return await get_card(db, vat)


@router.post("/company/discover")
async def company_discover(
    payload: DiscoverPayload,
    user: User = Depends(require_active_license),
):
    """🔍 Ανακάλυψη εταιρείας από ΑΦΜ — ΑΜΕΣΑ (όχι background).

    Χωρίς ΑΦΜ στο payload → χρησιμοποιεί το δηλωμένο users.vat_number.
    Αν δοθεί ΝΕΟ ΑΦΜ → γράφεται ΚΑΙ στο προφίλ (single source of truth):
    από εδώ και πέρα ο χρήστης «θυμάται» — awards/outcomes/Κάλχας το βλέπουν.
    """
    from datetime import datetime, timezone

    from backend.core.company_bi.discovery import discover_company
    from backend.core.company_bi.vat_flow import (
        is_valid_greek_vat,
        normalize_vat,
        resolve_user_vat,
        schedule_vat_harvest,
    )
    from backend.db.mongo import get_db

    db = get_db()
    afm = (payload.afm or "").strip() or await resolve_user_vat(db, user)
    if not afm:
        raise HTTPException(status_code=422,
                            detail="Δώσε ΑΦΜ (9 ψηφία) για την ανακάλυψη.")
    result = await discover_company(db, afm, user_id=user.id,
                                    force=payload.force)
    if not result.get("ok"):
        raise HTTPException(status_code=422,
                            detail="Το ΑΦΜ δεν είναι έγκυρο.")

    # Single source of truth: το ΑΦΜ μένει στο προφίλ (θυμάται!).
    vat = normalize_vat(afm)
    old = normalize_vat(getattr(user, "vat_number", None))
    if vat and is_valid_greek_vat(vat) and vat != old:
        await db["users"].update_one(
            {"_id": user.id},
            {"$set": {"vat_number": vat,
                      "updated_at": datetime.now(timezone.utc)}},
        )
        try:
            from backend.core.agent.supplier_twin import update_declared_profile

            await update_declared_profile(user.id, {"vat_number": vat})
        except Exception:  # noqa: BLE001 — ποτέ δεν σπάει την ανακάλυψη
            pass
        try:
            from backend.api.company_bi import invalidate_awards_cache

            invalidate_awards_cache(user.id)
        except Exception:  # noqa: BLE001
            pass
        schedule_vat_harvest(user.id, vat)
    return result


@router.get("/company")
async def company_lookup(
    afm: str | None = Query(None, min_length=9, max_length=9),
    name: str | None = Query(None, min_length=3, max_length=120),
    _user: User = Depends(require_active_license),
):
    if not afm and not name:
        raise HTTPException(status_code=422,
                            detail="Δώστε ΑΦΜ ή τουλάχιστον 3 χαρακτήρες "
                                   "επωνυμίας.")
    if afm:
        doc = await gemi.get_company_by_afm(afm)
        if not doc:
            return {"found": False}
        return {"found": True, "company": gemi.normalize_company(doc)}
    results = await gemi.search_companies(name=name, limit=10)
    return {"found": bool(results),
            "results": [gemi.normalize_company(r) for r in results]}


# ── 🤖 GEMI Autopilot — ΑΦΜ → έτοιμος κατάλογος (drafts!) ───────────────────

class AutocatalogPayload(BaseModel):
    afm: str | None = Field(default=None, max_length=20)


class AutocatalogSavePayload(BaseModel):
    items: list[dict] = Field(default_factory=list)


@router.post("/company/autocatalog")
async def company_autocatalog(
    payload: AutocatalogPayload,
    user: User = Depends(require_active_license),
):
    """🤖 GEMI Autopilot — σχέδιο καταλόγου από ΚΑΔ+σκοπό (ΔΕΝ αποθηκεύει!)."""
    import re as _re

    from backend.core.company_bi.vat_flow import resolve_user_vat
    from backend.core.ingestion.gemi_autopilot import generate_catalog_draft
    from backend.db.mongo import get_db

    db = get_db()
    afm = (payload.afm or "").strip()
    if not afm:
        afm = await resolve_user_vat(db, user) or ""
    if not _re.match(r"^\d{9}$", afm):
        raise HTTPException(status_code=400,
                            detail="Χρειάζεται έγκυρο 9ψήφιο ΑΦΜ.")
    return await generate_catalog_draft(db, afm)


@router.post("/company/autocatalog/save", status_code=201)
async def company_autocatalog_save(
    payload: AutocatalogSavePayload,
    user: User = Depends(require_active_license),
):
    """Αποθήκευση επιλεγμένων drafts → catalogs (user_approved=True!).

    Ο κατάλογος = ΔΙΚΟΣ ΤΟΥ — τα entries είναι μετά πλήρως επεξεργάσιμα!
    """
    import re as _re

    from backend.db.mongo import get_db
    from backend.models.catalog import AIGenerationMetadata, CatalogProduct

    db = get_db()
    created = 0
    items = (payload.items or [])[:25]
    for it in items:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()[:160]
        if len(name) < 4:
            continue
        existing = await db.catalogs.find_one(
            {"user_id": user.id, "name": name, "deleted_at": None},
            {"_id": 1})
        if existing:
            continue
        base = _re.sub(r"[^A-ZΑ-Ω0-9]", "", name.upper())[:10] or "GEMI"
        sku = base
        for i in range(1, 60):
            clash = await db.catalogs.find_one(
                {"user_id": user.id, "sku": sku}, {"_id": 1})
            if not clash:
                break
            sku = f"{base}-{i}"
        kind = (str(it.get("kind") or "service").lower()
                if str(it.get("kind") or "").lower() in ("product", "service")
                else "service")
        product = CatalogProduct(
            user_id=user.id,
            sku=sku,
            name=name,
            category="ΓΕΜΗ Autopilot",
            description=str(it.get("description") or "")[:300],
            ai_generated_cpv=[str(c) for c in (it.get("cpv_codes") or [])][:4],
            ai_generated_keywords=[str(k) for k in (it.get("keywords") or [])][:8],
            kind=kind,
            ai_generation_metadata=AIGenerationMetadata(
                source="gemi", cpv_source="inferred"),
            active=True,
        )
        res = await db.catalogs.insert_one(product.to_mongo())
        product.id = res.inserted_id
        try:
            from backend.core.embeddings.catalog_indexer import index_products

            await asyncio.to_thread(
                index_products, str(user.id), [product])
        except Exception:  # noqa: BLE001
            pass
        created += 1
    return {"created": created, "received": len(items)}
