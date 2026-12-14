"""Supplier Twin — ο ψηφιακός δίδυμος ΤΟΥ ΠΡΟΜΗΘΕΥΤΗ (του χρήστη).

Ό,τι μετράμε: κατάλογος, KB κάλυψη, πιστοποιητικά, track record από τον
σφόνδυλο, οικονομικά (user-input). Ό,τι δεν ξέρουμε: δηλώνεται από τον
χρήστη — αλλιώς null με ρητή σήμανση. ΠΟΤΕ εφεύρεση.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.db.mongo import get_db
from backend.db.repositories import bid_outcome_repo, supplier_economics_repo

DECLARED_FIELDS = ("staff_count", "years_in_public_procurement", "capacity_note", "financing_note", "kad_codes", "regions", "vat_number", "max_contract_eur", "declared_wins", "declared_bids")


async def _declared_profile(user_id: ObjectId) -> dict[str, Any]:
    doc = await get_db().supplier_profile.find_one({"user_id": user_id})
    out: dict[str, Any] = {}
    for key in DECLARED_FIELDS:
        value = (doc or {}).get(key)
        out[key] = value
        out[f"{key}_declared"] = value is not None
    return out


async def update_declared_profile(user_id: ObjectId, fields: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, raw in fields.items():
        if key not in DECLARED_FIELDS or raw is None:
            continue
        if key in ("staff_count", "years_in_public_procurement", "declared_wins", "declared_bids"):
            try:
                clean[key] = max(0, int(raw))
            except (TypeError, ValueError):
                continue
        elif key == "max_contract_eur":
            try:
                clean[key] = max(0.0, float(raw))
            except (TypeError, ValueError):
                continue
        elif key == "kad_codes":
            if isinstance(raw, str):
                codes = [c.strip() for c in raw.split(",") if c.strip()]
            elif isinstance(raw, list):
                codes = [str(c).strip() for c in raw if str(c).strip()]
            else:
                continue
            clean[key] = codes[:30]
        elif key == "regions":
            if isinstance(raw, list):
                from backend.core.geo.regions import _ALL_REGIONS

                clean[key] = [str(r) for r in raw if str(r) in _ALL_REGIONS][:13]
            else:
                continue
        else:
            clean[key] = str(raw)[:500]
    if clean:
        await get_db().supplier_profile.update_one(
            {"user_id": user_id},
            {"$set": {**clean, "updated_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
        # Το εταιρικό προφίλ τροφοδοτεί το completeness (υπηρεσίες) —
        # background rebuild του καταλόγου ώστε τα νούμερα να ανανεωθούν.
        try:
            import asyncio as _asyncio

            from backend.core.product_knowledge.service import rebuild_product_knowledge

            async def _rebuild_all() -> None:
                db = get_db()
                prods = await db.catalogs.find(
                    {"user_id": user_id, "active": True, "deleted_at": None}, {"_id": 1}
                ).to_list(None)
                for p in prods:
                    try:
                        await rebuild_product_knowledge(user_id, p["_id"])
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("profile rebuild kb failed for {}: {}", p["_id"], exc)

            _asyncio.create_task(_rebuild_all())
        except Exception:  # noqa: BLE001
            pass
    return await _declared_profile(user_id)


async def build_supplier_twin(user_id: ObjectId) -> dict[str, Any]:
    """Σύνθεση Supplier Twin — όλα τα στοιχεία με πηγή."""
    db = get_db()

    products = await db.catalogs.find(
        {"user_id": user_id, "active": True, "deleted_at": None}, {"sku": 1, "name": 1, "knowledge_completeness": 1}
    ).to_list(None)
    kb_values = [float(p.get("knowledge_completeness") or 0.0) for p in products]
    kb_coverage = round(sum(kb_values) / len(kb_values), 2) if kb_values else None

    # Πιστοποιητικά: linked KB docs με ημερομηνία λήξης (αν υπάρχει στο metadata)
    doc_ids: list[ObjectId] = []
    for p in products:
        for did in p.get("knowledge_document_ids") or []:
            if isinstance(did, ObjectId):
                doc_ids.append(did)
    certs: list[dict[str, Any]] = []
    if doc_ids:
        kb_docs = await db.product_knowledge_documents.find(
            {"_id": {"$in": doc_ids}, "user_id": user_id},
            {"title": 1, "metadata": 1, "expires_at": 1},
        ).to_list(None)
        for d in kb_docs:
            expires = d.get("expires_at") or ((d.get("metadata") or {}).get("expires_at"))
            certs.append({
                "title": d.get("title") or "πιστοποιητικό",
                "expires_at": expires,
                "expired": expires and expires < datetime.now(timezone.utc),
            })
    certs.sort(key=lambda c: (c.get("expires_at") or datetime.max.replace(tzinfo=timezone.utc)))

    # Track record: Ο προσωπικός σφόνδυλος του χρήστη (bid_outcomes)
    outcomes = await db[bid_outcome_repo.COLLECTION].find(
        {"user_id": user_id, **bid_outcome_repo.REAL_OUTCOMES_FILTER}).to_list(None)
    wins = sum(1 for o in outcomes if o.get("won"))
    track_record = {
        "bids": len(outcomes),
        "wins": wins,
        "win_rate": round(wins / len(outcomes), 3) if outcomes else None,
        "basis": "δηλωμένα αποτελέσματα προσφορών σου (bid_outcomes)",
    }

    economics = await supplier_economics_repo.get_economics(user_id)
    declared = await _declared_profile(user_id)

    from backend.db.repositories import catalog_profile_repo

    profile = await catalog_profile_repo.get_profile(user_id)
    cpv_groups = {
        "manual": list(profile.manual_cpv_roots if profile else []),
        "effective": list(profile.cpv_roots if profile else []),
        "source": "manual" if (profile and profile.manual_cpv_roots) else "auto",
        "basis": "ομάδες ΚΗΜΔΗΣ (CPV divisions) — χειροκίνητη επιλογή κερδίζει του detection",
    }

    return {
        "products": {
            "count": len(products),
            "kb_coverage": kb_coverage,
            "basis": "κατάλογος + Knowledge Base",
        },
        "cpv_groups": cpv_groups,
        "kad_codes": declared.get("kad_codes") or [],
        "certifications": {
            "items": certs,
            "count": len(certs),
            "expiring_soon": [c for c in certs if not c.get("expired") and c.get("expires_at") is not None],
            "basis": "συνδεδεμένα έγγραφα KB (CE/ISO κλπ)",
        },
        "economics": {
            "margin_pct": economics.get("margin_pct"),
            "margin_user_set": economics.get("margin_pct_user_set", False),
            "bid_cost_pct": economics.get("bid_cost_pct"),
            "financing_rate_pct": economics.get("financing_rate_pct"),
            "execution_risk_pct": economics.get("execution_risk_pct"),
            "basis": "δικές σου ρυθμίσεις (supplier_economics) — defaults σημαίνονται",
        },
        "track_record": track_record,
        "declared": {
            **declared,
            "basis": "όσα έχεις δηλώσει — τα υπόλοιπα null (δεν δηλώθηκαν)",
        },
    }
