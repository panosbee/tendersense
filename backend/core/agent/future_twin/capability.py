"""Capability Compiler v1 (Phase 4) — twin vs Supplier Twin.

Για κάθε ενεργό twin και για τον ΣΥΓΚΕΚΡΙΜΕΝΟ χρήστη:
προβλεπόμενες απαιτήσεις − επαληθευμένες ικανότητες = κενά με σειρά.

Κανόνες:
- «Άγνωστο» δεν είναι «λείπει» (unknown ≠ missing) — spec §8.1.
- Κάθε κενό αναφέρει ΚΑΙ το predicted field ΚΑΙ το supplier evidence.
- Αποχή του twin σε πεδίο → κενό UNKNOWN, όχι BLOCKER.
- Οι δράσεις είναι προτάσεις — θέλουν ανθρώπινη έγκριση (win_plan).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.db.mongo import get_db

ANALYSES = "capability_analyses"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _escaped(s: str) -> str:
    import re

    return re.escape(s or "")


def _oid(v: Any) -> Any:
    try:
        from bson import ObjectId

        return ObjectId(v)
    except Exception:
        return v


async def analyze_twin_for_user(
    project_key: str, user_id: Any
) -> dict[str, Any]:
    """Σύγκριση twin ↔ κατάλογος/ιστορικό του χρήστη → κενά + ετοιμότητα."""
    db = get_db()
    twin = await db["future_twins"].find_one({"key": project_key})
    if not twin:
        raise LookupError(f"twin {project_key} δεν υπάρχει — τρέξε πρώτα τον generator")

    fields = twin.get("fields") or {}
    cpv_field = fields.get("cpv_families") or {}
    budget_field = fields.get("budget") or {}
    window_field = fields.get("publication_window") or {}

    # ── Supplier evidence: κατάλογος + ιστορικό νικών/μέγιστη σύμβαση ──
    # ΜΙΑ πηγή αλήθειας CPV: ai_generated_cpv (το raw cpv_codes καταργήθηκε —
    # ήταν νεκρό πεδίο που δεν έγραφε ποτέ κανείς).
    catalog = await db["catalogs"].find(
        {"user_id": user_id, "active": True, "deleted_at": None},
        {"ai_generated_cpv": 1, "name": 1, "_id": 0},
    ).limit(500).to_list(500)
    supplier_cpv_roots: set[str] = set()
    for c in catalog:
        for cpv in list(c.get("ai_generated_cpv") or []):
            supplier_cpv_roots.add((cpv or "")[:2])
    # Και τα domain roots του profile (ακόμα κι αν τα προϊόντα δεν έχουν CPV) —
    # ΜΙΑ πηγή αλήθειας: DomainScope (manual > policy > detected).
    from backend.core.ai.domain_scope import build_domain_scope
    from backend.models.catalog_profile import CatalogProfile

    profile_doc = await db["catalog_profiles"].find_one({"user_id": user_id})
    try:
        profile_obj = CatalogProfile(**profile_doc) if profile_doc else None
    except Exception:  # noqa: BLE001
        profile_obj = None
    scope = build_domain_scope(profile_obj, user_id)
    for r in scope.roots:
        supplier_cpv_roots.add(str(r))

    supplier_twin = await db["supplier_twins"].find_one({"user_id": user_id})
    # ΤΑ ΔΗΛΩΜΕΝΑ ΣΤΟΙΧΕΙΑ ΖΟΥΝ ΣΤΟ supplier_profile (όχι στο supplier_twins)
    declared_doc = await db["supplier_profile"].find_one({"user_id": user_id})
    declared = dict(declared_doc or {})
    track = (supplier_twin or {}).get("track_record") or {}
    wins = track.get("wins")
    bids = track.get("bids")
    max_contract = None
    st = supplier_twin or {}
    for key in ("max_contract_eur", "largest_contract_eur"):
        if st.get(key):
            max_contract = float(st[key])
            break
    if max_contract is None and declared.get("max_contract_eur"):
        try:
            max_contract = float(declared["max_contract_eur"])
        except (TypeError, ValueError):
            pass
    if max_contract is None:
        vat = declared.get("vat_number") or st.get("vat_number") or st.get("vat")
        if not vat:
            # ΑΦΜ από το προφίλ του χρήστη (users doc)
            u = await db["users"].find_one({"_id": user_id})
            vat = (u or {}).get("vat_number")
        if vat:
            comp = await db["competitors"].find_one({"vat_number": str(vat).strip()})
            if comp and comp.get("total_cost_eur"):
                max_contract = float(comp["total_cost_eur"])
            elif comp and comp.get("contract_count"):
                max_contract = None  # τουλάχιστον έχει ιστορικό — δες πιο κάτω
        # fallback: ανάδοχος με βάση το company_name
        if max_contract is None:
            u2 = await db["users"].find_one({"_id": user_id})
            name = (u2 or {}).get("company_name")
            if name:
                comp = await db["competitors"].find_one(
                    {"name": {"$regex": _escaped(name.split("(")[0].strip()[:20]), "$options": "i"}})
                if comp and comp.get("total_cost_eur"):
                    max_contract = float(comp["total_cost_eur"])

    gaps: list[dict[str, Any]] = []

    # 1. Product portfolio — CPV κάλυψη
    predicted_roots = set(cpv_field.get("value") or [])
    if cpv_field.get("abstained"):
        gaps.append({
            "category": "PRODUCT_PORTFOLIO",
            "required_capability": "CPV κάλυψη του αντικειμένου",
            "gap_severity": "UNKNOWN",
            "reason": "η πρόβλεψη CPV απέχει — άγνωστο, όχι «λείπει»",
            "confidence": 0.0,
        })
    elif predicted_roots and not (predicted_roots & supplier_cpv_roots):
        gaps.append({
            "category": "PRODUCT_PORTFOLIO",
            "required_capability": f"CPV roots: {sorted(predicted_roots)}",
            "gap_severity": "HIGH",
            "reason": "ο κατάλογος δεν καλύπτει κανένα από τα προβλεπόμενα CPV roots",
            "confidence": cpv_field.get("confidence", 0.0),
        })
    elif predicted_roots:
        gaps.append({
            "category": "PRODUCT_PORTFOLIO",
            "required_capability": f"CPV roots: {sorted(predicted_roots)}",
            "gap_severity": "LOW",
            "reason": "καλύπτονται CPV roots — επαλήθευσε ανά είδος όταν βγει η διακήρυξη",
            "confidence": cpv_field.get("confidence", 0.0),
        })

    # 2. Financial capacity — budget vs μέγιστη ιστορική σύμβαση
    bv = (budget_field.get("value") or {}) if budget_field.get("abstained") is not True else None
    if bv and bv.get("last"):
        last_budget = float(bv["last"])
        if max_contract is None:
            gaps.append({
                "category": "FINANCIAL_CAPACITY",
                "required_capability": f"προϋπολογισμός ~€{last_budget:,.0f}",
                "gap_severity": "UNKNOWN",
                "reason": "δεν έχουμε μέγιστη ιστορική σύμβαση του χρήστη (άγνωστο, όχι αδυναμία)",
                "confidence": 0.0,
            })
        elif last_budget > 1.5 * max_contract:
            gaps.append({
                "category": "FINANCIAL_CAPACITY",
                "required_capability": f"προϋπολογισμός ~€{last_budget:,.0f}",
                "gap_severity": "HIGH",
                "reason": f"1.5× πάνω από τη μέγιστη ιστορική σύμβαση (€{max_contract:,.0f}) — εγγυητικές/χρηματοδότηση",
                "confidence": budget_field.get("confidence", 0.0),
            })

    # 3. Reference readiness — ιστορικό προσφορών
    # (τα δηλωμένα ζουν στο supplier_profile — declared_doc από πάνω)
    if wins is None and declared_doc and declared_doc.get("declared_wins") is not None:
        wins = int(declared_doc["declared_wins"])
    if bids is None and declared_doc and declared_doc.get("declared_bids") is not None:
        bids = int(declared_doc["declared_bids"])
    if wins is None or (not wins and not bids):
        # εναλλακτική πηγή: ΚΗΜΔΗΣ προφίλ αναδόχου (ΑΦΜ/όνομα)
        u = await db["users"].find_one({"_id": user_id})
        vat = (u or {}).get("vat_number") or (declared_doc or {}).get("vat_number")
        comp = None
        if vat:
            comp = await db["competitors"].find_one({"vat_number": str(vat).strip()})
        if not comp and (u or {}).get("company_name"):
            comp = await db["competitors"].find_one(
                {"name": {"$regex": _escaped(((u or {}).get("company_name") or "").split("(")[0].strip()[:20]),
                          "$options": "i"}})
        if comp and comp.get("contract_count"):
            gaps.append({
                "category": "REFERENCE_PROJECT",
                "required_capability": "ιστορικό δημοσίων συμβάσεων",
                "gap_severity": "LOW",
                "reason": f"ιστορικό {comp.get('contract_count')} συμβάσεων ΚΗΜΔΗΣ (από ΑΦΜ/επωνυμία) — επιβεβαίωσε συνάφεια αντικειμένου",
                "confidence": 0.8,
            })
        else:
            gaps.append({
                "category": "REFERENCE_PROJECT",
                "required_capability": "ιστορικό δημοσίων συμβάσεων",
                "gap_severity": "UNKNOWN",
                "reason": "δεν έχουμε καταχωρήσεις προσφορών (άγνωστο)",
                "confidence": 0.0,
            })
    elif wins and bids and wins / max(bids, 1) < 0.3:
        gaps.append({
            "category": "REFERENCE_PROJECT",
            "required_capability": "win-rate αναφοράς",
            "gap_severity": "MEDIUM",
            "reason": f"ιστορικό win-rate {wins}/{bids} κάτω του 30%",
            "confidence": 0.8,
        })

    # ── Readiness dimensions (απλά, τίμια) ─────────────────────────────
    dims = {
        "technical": 0.8 if (predicted_roots & supplier_cpv_roots) else 0.2,
        "reference": 0.7 if wins else 0.3,
        "financial": 0.8 if (bv and max_contract and float(bv["last"]) <= max_contract) else 0.4,
        "bid": 0.5,
    }
    blockers = [g for g in gaps if g["gap_severity"] == "HIGH"]
    unknowns = [g for g in gaps if g["gap_severity"] == "UNKNOWN"]
    overall = round(sum(dims.values()) / len(dims), 2)

    doc = {
        "twin_key": project_key,
        "user_id": user_id,
        "gaps": gaps,
        "readiness": dims,
        "overall_readiness": overall,
        "blockers": blockers,
        "unknowns": unknowns,
        "window_field": window_field,
        "generated_at": _now(),
    }
    await db[ANALYSES].update_one(
        {"twin_key": project_key, "user_id": user_id},
        {"$set": doc},
        upsert=True,
    )
    if isinstance(doc.get("generated_at"), datetime):
        doc["generated_at"] = doc["generated_at"].isoformat()
    doc["user_id"] = str(user_id)
    return doc


async def list_analyses(user_id: Any, *, limit: int = 30) -> list[dict[str, Any]]:
    db = get_db()
    cursor = db[ANALYSES].find({"user_id": user_id}).sort("generated_at", -1).limit(limit)
    out = []
    async for d in cursor:
        d.pop("_id", None)
        if isinstance(d.get("generated_at"), datetime):
            d["generated_at"] = d["generated_at"].isoformat()
        if d.get("user_id") is not None and not isinstance(d.get("user_id"), str):
            d["user_id"] = str(d["user_id"])
        out.append(d)
    return out
