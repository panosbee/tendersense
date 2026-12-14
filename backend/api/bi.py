"""BI API — ραντάρ λήξης, περιοδικότητα, benchmarks, μερίδια, ανταγωνιστές."""
from __future__ import annotations

import asyncio
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from loguru import logger

from backend.config import get_settings
from backend.core.bi import (
    COMPETITORS,
    EXPIRIES,
    MARKET_SHARE,
    RECURRING,
    _AMENDMENT_RE,
)
from backend.db.mongo import get_db
from backend.deps import (
    require_active_license as get_current_user,
    require_bi_report,
)
from backend.models.user import User

router = APIRouter(prefix="/api/bi", tags=["bi"])


@router.get("/average-awards")
async def average_awards(
    q: str = Query(..., min_length=2, description="Θεματική ή CPV prefix"),
    limit: int = Query(default=12, ge=1, le=30),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Μέσες αξίες αναθέσεων ανά θεματική — benchmark προσφορών υπηρεσιών."""
    from backend.core.bi.award_pricing import average_awards_by_thematic

    return await average_awards_by_thematic(prefix=q, limit=limit)


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _fold(s: str) -> str:
    """Κανονικοποίηση για search: NFKC + χωρίς τόνους + χωρίς
    τελείες/κενά/παύλες — ώστε «5η Υ.ΠΕ.» == «5η ΥΠΕ» == «5Η ΥΠΕ».)
    """
    s = unicodedata.normalize("NFKC", s or "")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    s = s.lower()
    return re.sub(r"[\s.\-()/]+", "", s)


def _display_name(s: str) -> str:
    """Οθόνη: ενιαία νομική μορφή (Α.Ε./Ι.Κ.Ε./κλπ) + NFKC ομογραφικά."""
    from backend.core.bi.entity_normalize import display_name

    return display_name(s)


def _cpv_norm(code: str) -> str:
    """'32580000-2' → '32580000' (η ταξινομία είναι χωρίς check digit)."""
    digits = "".join(ch for ch in (code or "") if ch.isdigit())
    return digits[:8]


async def _cpv_desc_map(codes: list[str]) -> dict[str, str]:
    """Πλήρεις κωδικοί → ελληνική περιγραφή από την τοπική ταξινομία."""
    if not codes:
        return {}
    db = get_db()
    out: dict[str, str] = {}
    norm = {_cpv_norm(c): c for c in codes if _cpv_norm(c)}
    docs = await db.cpv_codes.find({"code": {"$in": list(norm)}}).to_list(None)
    for d in docs:
        code = str(d.get("code"))
        desc = (d.get("description_el") or "").strip()
        if code in norm and desc:
            out[norm[code]] = desc
    missing = [n for n in norm if norm[n] not in out]
    if missing:
        parents: dict[str, str] = {}
        pdocs = await db.cpv_codes.find(
            {"code": {"$in": [n[:6] + "00" for n in missing]}}
        ).to_list(None)
        for d in pdocs:
            parents[str(d.get("code"))[:6]] = (d.get("description_el") or "").strip()
        for n in missing:
            out[norm[n]] = parents.get(n[:6], "")
    return out


async def _user_cpv_roots(user: User) -> list[str]:
    """CPV roots για το per-user scope του BI.

    Πρωταρχικά: τα roots του DOMAIN POLICY του καταλόγου (ό,τι το σύστημα
    αναγνώρισε σαν κλάδο του χρήστη — π.χ. medical_equipment → 33/18/38).
    Αυτό κρατάει έξω «τεχνικά» CPV που μπήκαν στα προϊόντα αλλά δεν είναι
    το domain του χρήστη (π.χ. 31711140 Ηλεκτρόδια → root 31 ηλεκτρολογικά).
    Fallback: τα raw CPV των προϊόντων.
    """
    from backend.db.repositories import catalog_profile_repo

    db = get_db()
    try:
        profile = await catalog_profile_repo.get_profile(user.id)
    except Exception:
        profile = None
    if profile is not None and profile.domain_policy is not None:
        policy = profile.domain_policy
        roots: set[str] = {
            p[:2] for p in (policy.allowed_cpv_prefixes or [])
            if len(p) >= 2 and p[:2].isdigit()
        }
        # Ambiguous prefixes μετράνε ΜΟΝΟ αν είναι ιατρικά (33xxxx) —
        # π.χ. το 31711140 «Ηλεκτρόδια» (root 31) ΔΕΝ τραβάει στο BI το
        # σύνολο των ηλεκτρολογικών.
        roots.update(
            item.prefix[:2]
            for item in (policy.ambiguous_cpv_prefixes or [])
            if item.prefix and item.prefix.startswith("33")
        )
        if roots:
            return sorted(roots)

    roots: set[str] = set()
    cursor = db.catalogs.find(
        {"user_id": user.id, "active": True, "deleted_at": None},
        {"ai_generated_cpv": 1},
    )
    async for doc in cursor:
        for code in doc.get("ai_generated_cpv") or []:
            digits = "".join(ch for ch in str(code) if ch.isdigit())
            if len(digits) >= 2:
                roots.add(digits[:2])
    return sorted(roots)


def _matches_user_scope(cpvs: list[str], roots: list[str]) -> bool:
    if not roots:
        return True  # χωρίς κατάλογο δεν περιορίζουμε
    return any(cpv[:2] in roots for cpv in cpvs)


async def _enrich_contractors(items: list[dict[str, Any]]) -> None:
    """Αντικατάσταση ονομάτων αναδόχων με ΓΕΜΗ επωνυμίες όπου υπάρχει ΑΦΜ."""
    db = get_db()
    vats: set[str] = set()
    for it in items:
        for c in it.get("contractors") or []:
            if isinstance(c, dict) and c.get("vat_number"):
                vats.add(c["vat_number"])
    if not vats:
        return
    profiles = {}
    cursor = db.company_profiles.find({"afm": {"$in": list(vats)}}, {"afm": 1, "name_el": 1})
    async for p in cursor:
        profiles[p.get("afm")] = p.get("name_el")
    for it in items:
        for c in it.get("contractors") or []:
            if not isinstance(c, dict):
                continue
            if c.get("vat_number") in profiles:
                c["name"] = profiles[c["vat_number"]]
            elif c.get("name"):
                c["name"] = _display_name(c["name"])


_AUTHORITY_ALIASES: dict[str, list[str]] = {
    "ΥΠΕ": [
        "Υ.ΠΕ.", "Υ.ΠΕ", "ΥΠΕ.", "ΥΓΕΙΟΝΟΜΙΚΗ ΠΕΡΙΦΕΡΕΙΑ",
        "ΥΓΕΙΟΝΟΜΙΚΗΣ ΠΕΡΙΦΕΡΕΙΑΣ", "ΔΥΠΕ", "Δ.Υ.ΠΕ.", "Δ.Υ.ΠΕ",
        "ΔΙΟΙΚΗΣΗ ΥΓΕΙΟΝΟΜΙΚΗΣ ΠΕΡΙΦΕΡΕΙΑΣ", "ΔΙΟΙΚΗΣΗΣ ΥΓΕΙΟΝΟΜΙΚΗΣ ΠΕΡΙΦΕΡΕΙΑΣ",
    ],
    "ΠΑΓΝΗ": ["ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΗΡΑΚΛΕΙΟΥ",
              "ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΝΟΣΟΚΟΜΕΙΟ ΗΡΑΚΛΕΙΟΥ"],
    "ΕΥΑΓΓΕΛΙΣΜΟΣ": ["ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΘΗΝΩΝ", "Γ.Ν.Α. ΕΥΑΓΓΕΛΙΣΜΟΣ"],
    "ΑΤΤΙΚΟΝ": ["ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΤΤΙΚΟΝ",
                "ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΤΤΙΚΟΝ"],
    "ΑΧΕΠΑ": ["ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΘΕΣΣΑΛΟΝΙΚΗΣ ΑΧΕΠΑ"],
    "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ": ["Γ.Ν.", "ΓΕΝΙΚΟΥ ΝΟΣΟΚΟΜΕΙΟΥ", "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ"],
    "ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΝΟΣΟΚΟΜΕΙΟ": ["Π.Γ.Ν.", "ΠΓΝ", "ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ"],
}


def _expand_authority_query(q: str) -> str:
    """«5η ΥΠΕ» → regex που πιάνει 5Η Υ.ΠΕ., 5η ΔΥΠΕ, 5η ΥΓΕΙΟΝΟΜΙΚΗ ΠΕΡΙΦΕΡΕΙΑ…"""
    tokens: list[str] = []
    for key, aliases in _AUTHORITY_ALIASES.items():
        if re.search(key, q, re.I):
            tokens.extend(aliases)
    tokens.append(q)
    return "|".join(re.escape(t) for t in tokens)


def _authority_fold_variants(q: str) -> list[str]:
    """Fold-variants του ερωτήματος — π.χ. «5η ΥΠΕ» → 5ηυπε, 5ηγειονομικηπεριφερεια,
    5ηδυπε, 5ηδιοικησηυγειονομικηςπεριφερειας… (ο μοναδικός σίγουρος τρόπος
    να βρεις το «5Η ΥΓΕΙΟΝΟΜΙΚΗ ΠΕΡΙΦΕΡΕΙΑ ΘΕΣΣΑΛΙΑΣ» από «5η ΥΠΕ»)."""
    variants = {_fold(q)}
    for key, aliases in _AUTHORITY_ALIASES.items():
        m = re.search(key, q, re.I)
        if not m:
            continue
        prefix = q[:m.start()]
        suffix = q[m.end():]
        for a in aliases:
            variants.add(_fold(prefix + a + suffix))
    return sorted(variants, key=len, reverse=True)


@router.get("/expiries")
async def expiries(
    query: str | None = Query(default=None, max_length=100),
    authority: str | None = Query(default=None, max_length=100),
    cpv: str | None = Query(default=None, max_length=30),
    min_days: int = Query(default=0, ge=0, le=730),
    max_days: int = Query(default=365, ge=1, le=1095),
    user_scope: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("radar")),
) -> dict[str, Any]:
    """Ραντάρ λήξης συμβάσεων (ΚΗΜΔΗΣ) — μόνο ανανεώσιμες (≥90 ημέρες, ≥€30k)."""
    db = get_db()
    roots = await _user_cpv_roots(user) if user_scope else []
    q: dict[str, Any] = {}
    if authority:
        q["organization_name"] = {"$regex": _expand_authority_query(authority), "$options": "i"}
    if cpv:
        digits = "".join(ch for ch in cpv if ch.isdigit())
        if digits:
            q["cpvs"] = {"$regex": digits[:6]}
    if min_days:
        q["days_until_expiry"] = {"$gte": min_days}
    q.setdefault("days_until_expiry", {})
    if isinstance(q["days_until_expiry"], dict):
        q["days_until_expiry"] = {**q["days_until_expiry"], "$lte": max_days}
    cursor = db[EXPIRIES].find(q).sort("computed_expiry", 1).limit(limit * 3)
    items: list[dict[str, Any]] = []
    q_fold = _fold(query) if query else None
    a_folds = _authority_fold_variants(authority) if authority else None
    async for doc in cursor:
        hay = ((doc.get("title") or "") + " " + (doc.get("organization_name") or "")).lower()
        if query and query.lower() not in hay:
            continue
        org_name = _display_name(doc.get("organization_name") or "")
        if a_folds:
            org_fold = _fold(org_name)
            if not any(v in org_fold for v in a_folds):
                continue
        cpvs = doc.get("cpvs") or []
        if user_scope and not _matches_user_scope(cpvs, roots):
            continue
        items.append({
            "adam": doc.get("adam"),
            "title": doc.get("title"),
            "authority": org_name,
            "expires_at": _iso(doc.get("computed_expiry")),
            "days_until_expiry": doc.get("days_until_expiry"),
            "start_date": _iso(doc.get("start_date")),
            "duration_days": doc.get("duration_days"),
            "contractors": doc.get("contractors") or [],
            "total_cost_eur": doc.get("total_cost_without_vat") or doc.get("total_cost_with_vat"),
            "budget_eur": doc.get("contract_budget"),
            "cpvs": cpvs,
        })
        if len(items) >= limit:
            break
    await _enrich_contractors(items)
    # CPV περιγραφές για όλα τα items (μία κλήση)
    all_codes = {cpv for it in items for cpv in it.get("cpvs") or []}
    desc_map = await _cpv_desc_map(list(all_codes))
    for it in items:
        it["cpv_descriptions"] = {c: desc_map.get(c, "") for c in it.get("cpvs") or []}
    return {"total": len(items), "items": items}


@router.get("/recurring")
async def recurring(
    query: str | None = Query(default=None, max_length=100),
    cpv: str | None = Query(default=None, max_length=30),
    min_appearances: int | None = Query(default=None, ge=2, le=10),
    user_scope: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("recurring")),
) -> dict[str, Any]:
    """Περιοδικές προμήθειες: ίδιος φορέας + ίδια CPV οικογένεια που επανεμφανίζεται.

    «Ο φορέας Χ προκηρύσσει καθαριότητα κάθε 12 μήνες εδώ και N χρόνια —
    επόμενη αναμενόμενη προκήρυξη, κάτοχος, μέση αξία.»
    """
    db = get_db()
    roots = await _user_cpv_roots(user) if user_scope else []
    default_min = get_settings().bi_recurring_min_appearances
    q: dict[str, Any] = {"appearances": {"$gte": min_appearances or default_min}}
    if cpv:
        digits = "".join(ch for ch in cpv if ch.isdigit())
        if digits:
            q["cpv6"] = {"$regex": digits[:6]}
    elif user_scope and roots:
        # Φίλτρο ΣΤΟ QUERY (πριν το limit) — αλλιώς το python-filter μετά το
        # limit χάνει σχεδόν τα πάντα όταν τα πρώτα docs είναι άλλου κλάδου.
        q["cpv6"] = {"$regex": "^(" + "|".join(re.escape(r) for r in roots) + ")"}
    cursor = db[RECURRING].find(q).sort("next_prediction", 1).limit(limit * 2)
    items: list[dict[str, Any]] = []
    q_fold = _fold(query) if query else None
    now = datetime.now(UTC)
    async for doc in cursor:
        org_name = _display_name(doc.get("organization_name") or "")
        hay = org_name.lower()
        if query and query.lower() not in hay and (not q_fold or q_fold not in _fold(org_name)):
            continue
        cpv6 = doc.get("cpv6") or ""
        if user_scope and roots and cpv6[:2] not in roots:
            continue
        next_pred = doc.get("next_prediction")
        days_until = int((next_pred - now).days) if next_pred else None
        items.append({
            "organization": org_name,
            "organization_key": doc.get("organization_key"),
            "cpv": cpv6,
            "full_cpv": doc.get("full_cpv"),
            "appearances": doc.get("appearances"),
            "years": doc.get("years"),
            "cycle_years": doc.get("cycle_years"),
            "last_start": _iso(doc.get("last_start")),
            "next_prediction": _iso(next_pred),
            "days_until": days_until,
            "months_until": round(days_until / 30, 1) if days_until is not None else None,
            "contract_count": doc.get("contract_count"),
            "contracts_per_year": doc.get("contracts_per_year"),
            "pattern_type": doc.get("pattern_type", "renewable"),
            "avg_cost_eur": doc.get("avg_cost_eur"),
            "top_contractors": doc.get("top_contractors"),
        })
        if len(items) >= limit:
            break
    await _enrich_contractors(
        [{"contractors": i.get("top_contractors")} for i in items]
    )
    # Περιγραφές CPV (full 8ψήφιος, fallback στο 6ψήφιο επίπεδο)
    codes = {it.get("full_cpv") for it in items if it.get("full_cpv")}
    desc_map = await _cpv_desc_map(list(codes))
    for it in items:
        it["cpv_description"] = desc_map.get(it.get("full_cpv") or "", "") or desc_map.get((it.get("cpv") or "")[:6], "")
    return {
        "total": len(items), "items": items, "min_appearances": min_appearances or default_min,
        "user_scoped": bool(roots), "scope_roots": roots,
    }


@router.get("/benchmarks")
async def benchmarks(
    query: str = Query(min_length=2, max_length=120),
    authority: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    _: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("prices")),
) -> dict[str, Any]:
    """Ιστορικές τιμές ανά μονάδα από τις συμβάσεις ΚΗΜΔΗΣ."""
    db = get_db()
    q: dict[str, Any] = {
        "cancelled": False,
        "objects.unit_price_eur": {"$ne": None},
        "objects.short_description": {"$regex": query, "$options": "i"},
    }
    if authority:
        q["organization_name"] = {"$regex": authority, "$options": "i"}
    cursor = (
        db.kimdis_contracts
        .find(q, {
            "adam": 1, "title": 1, "organization_name": 1, "contract_signed_date": 1,
            "objects": 1, "contractors": 1,
        })
        .sort("contract_signed_date", -1)
        .limit(limit * 3)
    )
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    async for doc in cursor:
        for obj in doc.get("objects") or []:
            desc = (obj.get("short_description") or "").lower()
            if query.lower() not in desc or obj.get("unit_price_eur") is None:
                continue
            key = f"{doc.get('adam')}:{desc[:60]}"
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "adam": doc.get("adam"),
                "title": doc.get("title"),
                "authority": doc.get("organization_name"),
                "signed_date": _iso(doc.get("contract_signed_date")),
                "description": (obj.get("short_description") or "")[:220],
                "quantity": obj.get("quantity"),
                "unit": obj.get("unit"),
                "unit_price_eur": obj.get("unit_price_eur"),
                "total_cost_eur": obj.get("cost_without_vat"),
                "cpvs": obj.get("cpvs"),
                "contractors": [c.get("name") for c in (doc.get("contractors") or [])],
            })
            if len(rows) >= limit:
                break
        if len(rows) >= limit:
            break
    return {"total": len(rows), "items": rows}


@router.get("/market-share")
async def market_share(
    cpv: str | None = Query(default=None, max_length=30),
    authority: str | None = Query(default=None, max_length=100),
    year: int | None = Query(default=None, ge=2015, le=2100),
    limit: int = Query(default=20, ge=1, le=100),
    user_scope: bool = Query(default=True),
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("share")),
) -> dict[str, Any]:
    """Μερίδιο αγοράς ανά προμηθευτή (ΑΦΜ) / CPV / φορέα / έτος."""
    db = get_db()
    roots = await _user_cpv_roots(user) if user_scope else []
    q: dict[str, Any] = {}
    if cpv:
        digits = "".join(ch for ch in cpv if ch.isdigit())
        if digits:
            q["cpv"] = {"$regex": digits[:6]}
    elif user_scope and roots:
        q["cpv"] = {"$regex": "^(" + "|".join(re.escape(r) for r in roots) + ")"}
    if authority:
        q["organization_name"] = {"$regex": authority, "$options": "i"}
    if year:
        q["year"] = year
    cursor = db[MARKET_SHARE].find(q).sort("total_cost_eur", -1).limit(limit * 3)
    items = []
    async for doc in cursor:
        cpv_code = doc.get("cpv") or ""
        if user_scope and roots and cpv_code[:2] not in roots:
            continue
        items.append({
            "company": _display_name(doc.get("name") or doc.get("vat_number") or ""),
            "vat_number": doc.get("vat_number"),
            "cpv": doc.get("cpv"),
            "authority": _display_name(doc.get("organization_name") or ""),
            "year": doc.get("year"),
            "contracts": doc.get("contract_count"),
            "total_cost_eur": doc.get("total_cost_eur"),
        })
        if len(items) >= limit:
            break
    codes = {it.get("cpv") for it in items if it.get("cpv")}
    desc_map = await _cpv_desc_map(list(codes))
    for it in items:
        it["cpv_description"] = desc_map.get(it.get("cpv") or "", "")
    return {
        "total": len(items), "items": items,
        "user_scoped": bool(roots), "scope_roots": roots,
    }


@router.get("/competitor")
async def competitor_profile(
    company: str = Query(min_length=2, max_length=120),
    _: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("competitor")),
) -> dict[str, Any]:
    """Προφίλ ανταγωνιστή από τις συμβάσεις ΚΗΜΔΗΣ (+ΓΕΜΗ αν υπάρχει)."""
    db = get_db()
    doc = await db[COMPETITORS].find_one({
        "$or": [
            {"name": {"$regex": company, "$options": "i"}},
            {"vat_number": company.strip()},
        ]
    })
    if not doc:
        return {"error": "Δεν βρέθηκε ανάδοχος με αυτά τα στοιχεία στο ΚΗΜΔΗΣ."}
    profile = {
        "company": _display_name(doc.get("name") or ""),
        "vat_number": doc.get("vat_number"),
        "contracts": doc.get("contract_count"),
        "total_cost_eur": doc.get("total_cost_eur"),
        "organizations": [_display_name(o) for o in (doc.get("organizations") or [])],
        "top_cpvs": doc.get("top_cpvs"),
        "first_signed": _iso(doc.get("first_signed")),
        "last_signed": _iso(doc.get("last_signed")),
    }
    if profile["top_cpvs"]:
        desc_map = await _cpv_desc_map(list(profile["top_cpvs"]))
        profile["cpv_descriptions"] = {
            c: desc_map.get(c, "") for c in profile["top_cpvs"]
        }
    vat = doc.get("vat_number")
    if vat:
        gemi_doc = await db.company_profiles.find_one({"afm": vat})
        if gemi_doc:
            profile["gemi"] = {
                "name_el": gemi_doc.get("name_el"),
                "legal_type": (gemi_doc.get("legal_type") or {}).get("descr") if isinstance(gemi_doc.get("legal_type"), dict) else None,
                "city": gemi_doc.get("city"),
                "url": gemi_doc.get("url"),
                "is_active": gemi_doc.get("is_active"),
            }
    return profile


# ═══════════════════════════════════════════════════════════════════════
# Features v2 — πληρωμές, εκπτώσεις, κάτοχοι, λευκά σημεία, κοινοπραξίες,
# περιοριστικότητα. Κάθε νούμερο απαντάει σε: να κατέβω / σε τι τιμή /
# εναντίον ποιου. Νούμερα ντετερμινιστικά + AI ερμηνεία (fail-closed).
# ═══════════════════════════════════════════════════════════════════════

# ── 1. Συμπεριφορά πληρωμών ανά φορέα ────────────────────────────────────────

@router.get("/payments")
async def payment_behavior(
    authority: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    narrate_top: bool = Query(default=False),
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("payments")),
) -> dict[str, Any]:
    """«Πόσες μέρες κάνει πραγματικά ο φορέας να πληρώσει;» — από εντολές
    πληρωμών ΚΗΜΔΗΣ συνδεδεμένες με συμβάσεις."""
    from backend.core.bi.features import PAYMENT_BEHAVIOR
    from backend.core.bi.narrator import narrate

    db = get_db()
    q: dict[str, Any] = {}
    a_folds = _authority_fold_variants(authority) if authority else None
    if authority:
        q["organization_name"] = {"$regex": _expand_authority_query(authority), "$options": "i"}
    cursor = db[PAYMENT_BEHAVIOR].find(q).sort("median_days", -1).limit(limit * 3)
    items: list[dict[str, Any]] = []
    async for doc in cursor:
        org_name = _display_name(doc.get("organization_name") or "")
        if a_folds:
            org_fold = _fold(org_name)
            if not any(v in org_fold for v in a_folds):
                continue
        items.append({
            "authority": org_name,
            "organization_key": doc.get("organization_key"),
            "payments_count": doc.get("payments_count"),
            "median_days": doc.get("median_days"),
            "avg_days": doc.get("avg_days"),
            "p90_days": doc.get("p90_days"),
            "within_60_pct": doc.get("within_60_pct"),
            "within_90_pct": doc.get("within_90_pct"),
            "trend_pct": doc.get("trend_pct"),
            "latest_payment": _iso(doc.get("latest_payment")),
        })
        if len(items) >= limit:
            break
    narrative = None
    if narrate_top and items:
        narrative = await narrate("payments", {
            "authority": items[0]["authority"],
            "payments_count": items[0]["payments_count"],
            "median_days": items[0]["median_days"],
            "p90_days": items[0]["p90_days"],
            "within_60_pct": items[0]["within_60_pct"],
            "within_90_pct": items[0]["within_90_pct"],
            "trend_6mo_pct": items[0]["trend_pct"],
        })
    return {"total": len(items), "items": items, "narrative": narrative}


@router.get("/payments/narrate")
async def payments_narrate(
    org_key: str = Query(min_length=2, max_length=40),
    _: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("payments")),
) -> dict[str, Any]:
    """AI ερμηνεία για ΣΥΓΚΕΚΡΙΜΕΝΟ φορέα (per-row ✨) — ονομαστικά."""
    from backend.core.bi.features import PAYMENT_BEHAVIOR
    from backend.core.bi.narrator import narrate

    db = get_db()
    doc = await db[PAYMENT_BEHAVIOR].find_one({"organization_key": org_key})
    if not doc:
        return {"error": "Δεν βρέθηκαν στατιστικά πληρωμών για αυτόν τον φορέα."}
    # Μέσος όρος της αγοράς — για να μιλάει το κείμενο με συγκρίσεις, όχι γενικότητες
    medians = [
        d.get("median_days") for d in await db[PAYMENT_BEHAVIOR].find(
            {"median_days": {"$ne": None}}, {"median_days": 1}
        ).to_list(None)
    ]
    market_median = None
    if medians:
        medians.sort()
        market_median = medians[len(medians) // 2]
    narrative = await narrate("payments", {
        "authority": doc.get("organization_name"),
        "payments_count": doc.get("payments_count"),
        "median_days": doc.get("median_days"),
        "avg_days": doc.get("avg_days"),
        "p90_days": doc.get("p90_days"),
        "within_60_pct": doc.get("within_60_pct"),
        "within_90_pct": doc.get("within_90_pct"),
        "trend_6mo_pct": doc.get("trend_pct"),
        "market_median_days": market_median,
        "latest_payment": _iso(doc.get("latest_payment")),
    })
    return {"narrative": narrative}


# ── 2. Καμπύλη έκπτωσης ─────────────────────────────────────────────────────

@router.get("/discounts")
async def discounts(
    cpv: str | None = Query(default=None, max_length=30),
    authority: str | None = Query(default=None, max_length=100),
    year: int | None = Query(default=None, ge=2015, le=2100),
    budget: float | None = Query(default=None, gt=0, le=10_000_000_000),
    user_scope: bool = Query(default=True),
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("discounts")),
) -> dict[str, Any]:
    """«Πόσο κάτω από τον προϋπολογισμό κλείνει ο νικητής;» Ανά φορέα × CPV
    × έτος. Με budget= δίνουμε AI τιμή-στόχο για νέο διαγωνισμό."""
    from backend.core.bi.features import DISCOUNTS
    from backend.core.bi.narrator import narrate

    db = get_db()
    roots = await _user_cpv_roots(user) if user_scope else []
    q: dict[str, Any] = {}
    if cpv:
        digits = "".join(ch for ch in cpv if ch.isdigit())
        if digits:
            q["cpv6"] = {"$regex": digits[:6]}
    elif user_scope and roots:
        q["cpv6"] = {"$regex": "^(" + "|".join(re.escape(r) for r in roots) + ")"}
    if authority:
        q["organization_name"] = {"$regex": _expand_authority_query(authority), "$options": "i"}
    if year:
        q["year"] = year
    # n>=2: οι μεμονωμένες συμβάσεις (67% των rows!) = θόρυβος — ένα δείγμα
    # «1/4» (π.χ. ετήσιο budget vs τμηματικό cost!) δεν είναι «έκπτωση»!
    if "contract_count" not in q:
        q["contract_count"] = {"$gte": 2}
    # «Βαριά» πρώτα (περισσότερες συμβάσεις) — τα ακραία μονοδείγματα δεν
    # οδηγούν τη λίστα (η αγορά = μέσος 3.9%, όχι -75%!)
    cursor = db[DISCOUNTS].find(q).sort(
        [("year", -1), ("contract_count", -1), ("avg_discount_pct", -1)]
    ).limit(limit * 3)
    items: list[dict[str, Any]] = []
    async for doc in cursor:
        cpv6 = doc.get("cpv6") or ""
        if user_scope and roots and cpv6[:2] not in roots:
            continue
        items.append({
            "authority": _display_name(doc.get("organization_name") or ""),
            "organization_key": doc.get("organization_key"),
            "cpv": doc.get("cpv6"),
            "year": doc.get("year"),
            "contract_count": doc.get("contract_count"),
            "avg_discount_pct": doc.get("avg_discount_pct"),
            "median_discount_pct": doc.get("median_discount_pct"),
            "min_discount_pct": doc.get("min_discount_pct"),
            "max_discount_pct": doc.get("max_discount_pct"),
            "avg_budget_eur": doc.get("avg_budget_eur"),
            "avg_final_eur": doc.get("avg_final_eur"),
        })
        if len(items) >= limit:
            break
    codes = {f"{it.get('cpv')}" for it in items if it.get("cpv")}
    desc_map = await _cpv_desc_map([c + "00" for c in codes])
    for it in items:
        it["cpv_description"] = desc_map.get(it.get("cpv") + "00", "")
    target = None
    if budget and items:
        relevant = [i for i in items if not year or i["year"] == year][:8]
        if relevant:
            target = await narrate("discounts", {
                "historical": relevant,
                "new_budget_eur": budget,
            })
    # 🌍 Η ΠΡΑΓΜΑΤΙΚΗ αγορά: μέσος όρος (n>=2) — το «3.9%», όχι τα ακραία!
    market_summary = None
    try:
        agg = await db[DISCOUNTS].aggregate([
            {"$match": {"contract_count": {"$gte": 2}}},
            {"$group": {"_id": None, "avg": {"$avg": "$avg_discount_pct"},
                        "med": {"$avg": "$median_discount_pct"},
                        "pts": {"$sum": 1}}},
        ]).to_list(1)
        if agg:
            market_summary = {
                "avg_discount_pct": round(agg[0]["avg"] or 0, 1),
                "median_discount_pct": round(agg[0]["med"] or 0, 1),
                "points": agg[0]["pts"],
                "note": ("Ο μέσος όρος ΟΛΗΣ της αγοράς (n>=2!) — τα -70%/"
                         "-75% αφορούν μεμονωμένα «ανόμοια μεγέθη» (π.χ. "
                         "ετήσιο budget vs τμηματικό cost) και δεν είναι "
                         "εκπτώσεις!"),
            }
    except Exception:  # noqa: BLE001
        market_summary = None

    return {
        "total": len(items), "items": items, "target_price_narrative": target,
        "market_summary": market_summary,
        "user_scoped": bool(roots), "scope_roots": roots,
    }


# ── 3. Ισχύς κατόχου ────────────────────────────────────────────────────────

@router.get("/incumbency")
async def incumbency(
    cpv: str | None = Query(default=None, max_length=30),
    authority: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    narrate_top: bool = Query(default=False),
    user_scope: bool = Query(default=True),
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("incumbency")),
) -> dict[str, Any]:
    """«Πόσο πολιορκήσιμο είναι το φέουδο;» Σερί συνεχόμενων νικών ανά
    φορέα × CPV — bid/no-bid με αριθμούς αντί προαίσθημα."""
    from backend.core.bi.features import INCUMBENCY
    from backend.core.bi.narrator import narrate

    db = get_db()
    roots = await _user_cpv_roots(user) if user_scope else []
    q: dict[str, Any] = {}
    if cpv:
        digits = "".join(ch for ch in cpv if ch.isdigit())
        if digits:
            q["cpv6"] = {"$regex": digits[:6]}
    elif user_scope and roots:
        q["cpv6"] = {"$regex": "^(" + "|".join(re.escape(r) for r in roots) + ")"}
    if authority:
        q["organization_name"] = {"$regex": _expand_authority_query(authority), "$options": "i"}
    cursor = db[INCUMBENCY].find(q).sort("score", -1).limit(limit * 3)
    items: list[dict[str, Any]] = []
    async for doc in cursor:
        cpv6 = doc.get("cpv6") or ""
        if user_scope and roots and cpv6[:2] not in roots:
            continue
        items.append({
            "authority": _display_name(doc.get("organization_name") or ""),
            "organization_key": doc.get("organization_key"),
            "cpv": doc.get("cpv6"),
            "holder": _display_name(doc.get("holder_name") or ""),
            "holder_vat": doc.get("holder_vat"),
            "current_streak": doc.get("current_streak"),
            "years_observed": doc.get("years_observed"),
            "first_year": doc.get("first_year"),
            "last_year": doc.get("last_year"),
            "competitors_count": doc.get("competitors_count"),
            "contract_count": doc.get("contract_count"),
            "score": doc.get("score"),
        })
        if len(items) >= limit:
            break
    codes = {f"{it.get('cpv')}" for it in items if it.get("cpv")}
    desc_map = await _cpv_desc_map([c + "00" for c in codes])
    for it in items:
        it["cpv_description"] = desc_map.get(it.get("cpv") + "00", "")
    narrative = None
    if narrate_top and items:
        narrative = await narrate("incumbency", {
            "authority": items[0]["authority"],
            "category": items[0]["cpv_description"] or items[0]["cpv"],
            "holder": items[0]["holder"],
            "current_streak_years": items[0]["current_streak"],
            "years_observed": items[0]["years_observed"],
            "competitors_count": items[0]["competitors_count"],
            "score": items[0]["score"],
        })
    return {
        "total": len(items), "items": items, "narrative": narrative,
        "user_scoped": bool(roots), "scope_roots": roots,
    }


@router.get("/incumbency/narrate")
async def incumbency_narrate(
    org_key: str = Query(min_length=2, max_length=40),
    cpv: str = Query(min_length=2, max_length=10),
    _: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("incumbency")),
) -> dict[str, Any]:
    """AI γνώμη για ΣΥΓΚΕΚΡΙΜΕΝΟ ζεύγος φορέα×κατηγορίας (per-row ✨)."""
    from backend.core.bi.features import INCUMBENCY
    from backend.core.bi.narrator import narrate

    db = get_db()
    doc = await db[INCUMBENCY].find_one({
        "organization_key": org_key,
        "cpv6": {"$regex": "^" + re.escape(cpv[:6])},
    })
    if not doc:
        return {"error": "Δεν βρέθηκε ιστορικό νικητών για αυτό το ζεύγος."}
    codes = [doc.get("cpv6") + "00"]
    desc_map = await _cpv_desc_map(codes)
    category = desc_map.get(doc.get("cpv6") + "00", "") or doc.get("cpv6")
    narrative = await narrate("incumbency", {
        "authority": doc.get("organization_name"),
        "category": category,
        "holder": doc.get("holder_name"),
        "current_streak_years": doc.get("current_streak"),
        "years_observed": doc.get("years_observed"),
        "first_year": doc.get("first_year"),
        "last_year": doc.get("last_year"),
        "competitors_count": doc.get("competitors_count"),
        "score": doc.get("score"),
    })
    return {"narrative": narrative}


# ── 4. Λευκά σημεία (per-user) ──────────────────────────────────────────────

@router.get("/whitespots")
async def white_spots(
    months: int = Query(default=24, ge=6, le=60),
    limit: int = Query(default=25, ge=1, le=100),
    user: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("whitespots")),
) -> dict[str, Any]:
    """«Φορείς που αγόρασαν τις κατηγορίες σου αλλά ποτέ από εσένα.»

    Καθαρή αριθμητική συνόλων: καταλόγοι χρήστη → CPV roots → φορείς με
    συμβάσεις σε αυτά τα CPV τους τελευταίους μήνες → φορείς όπου το ΑΦΜ
    του χρήστη δεν εμφανίζεται ΠΟΤΕ στους αναδόχους."""
    from backend.core.bi.narrator import narrate

    db = get_db()
    vat = (user.vat_number or "").strip()
    if not vat:
        return {"requires_vat": True, "items": [],
                "message": "Πρόσθεσε το ΑΦΜ της εταιρείας σου στο προφίλ για να εντοπίσω λευκά σημεία."}
    roots = await _user_cpv_roots(user)
    if not roots:
        return {"requires_catalog": True, "items": [],
                "message": "Δεν έχεις ενεργό κατάλογο με CPV — τα λευκά σημεία υπολογίζονται από τον κατάλογό σου."}
    now = datetime.now(UTC)
    since = now - timedelta(days=int(months * 30.44))
    regex = "^(" + "|".join(re.escape(r) for r in roots) + ")"

    pipeline = [
        {"$match": {
            "cancelled": False,
            "start_date": {"$gte": since},
            "organization_key": {"$ne": None},
            "title": {"$not": _AMENDMENT_RE},
        }},
        {"$unwind": "$contractors"},
        {"$unwind": "$objects"},
        {"$unwind": "$objects.cpvs"},
        # Sanity σε επίπεδο object (όπως market_share): κόβει demo/λάθος
        # εγγραφές — cost 0<x<1δισ. και ΟΧΙ ίσο με το ΑΦΜ του αναδόχου.
        {"$match": {
            "objects.cost_without_vat": {"$gt": 0, "$lt": 1_000_000_000},
            "$expr": {"$not": {"$eq": [
                {"$toString": "$objects.cost_without_vat"},
                "$contractors.vat_number",
            ]}},
        }},
        {"$match": {"objects.cpvs": {"$regex": regex}}},
        {"$group": {
            "_id": {"org": "$organization_key", "org_name": "$organization_name", "cpv6": {"$substrCP": ["$objects.cpvs", 0, 6]}},
            "contracts": {"$addToSet": "$adam"},
            "value": {"$sum": "$objects.cost_without_vat"},
            "last_date": {"$max": "$start_date"},
        }},
        {"$sort": {"value": -1}},
        {"$limit": limit * 4},
    ]
    rows: list[dict[str, Any]] = []
    async for doc in db.kimdis_contracts.aggregate(pipeline):
        rows.append({
            "organization_key": doc["_id"]["org"],
            "authority": _display_name(doc["_id"]["org_name"] or ""),
            "cpv": doc["_id"]["cpv6"],
            "contract_count": len(doc.get("contracts") or []),
            "total_value_eur": round(doc.get("value") or 0, 2),
            "last_date": _iso(doc.get("last_date")),
        })
    # Ποια ζεύγη (φορέας, cpv6) έχουν τον χρήστη σαν ανάδοχο (ποτέ);
    presence: set[tuple[str, str]] = set()
    pcursor = db.kimdis_contracts.find(
        {"cancelled": False, "contractors.vat_number": vat},
        {"organization_key": 1, "objects": 1},
    )
    async for cdoc in pcursor:
        org = cdoc.get("organization_key")
        if not org:
            continue
        for o in cdoc.get("objects") or []:
            for cp in o.get("cpvs", []):
                presence.add((org, cp[:6]))
    items = [r for r in rows if (r["organization_key"], r["cpv"]) not in presence][:limit]
    codes = {f"{it.get('cpv')}" for it in items if it.get("cpv")}
    desc_map = await _cpv_desc_map([c + "00" for c in codes])
    for it in items:
        it["cpv_description"] = desc_map.get(it.get("cpv") + "00", "")
    narrative = None
    if items:
        narrative = await narrate("whitespots", {
            "company_afm": vat,
            "whitespots": [
                {"authority": i["authority"], "category": i["cpv_description"] or i["cpv"],
                 "contracts": i["contract_count"], "total_eur": i["total_value_eur"],
                 "last": i["last_date"]}
                for i in items[:10]
            ],
        })
    return {"total": len(items), "items": items, "narrative": narrative}


# ── 5. Γράφος κοινοπραξιών ──────────────────────────────────────────────────

@router.get("/network")
async def jv_network(
    company: str = Query(min_length=2, max_length=120),
    _: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("network")),
) -> dict[str, Any]:
    """«Ποιος συμπράττει με ποιον;» Ego-network εταιρείας από κοινές
    αναθέσεις στο ΚΗΜΔΗΣ."""
    from backend.core.bi.features import JV_EDGES, JV_NODES
    from backend.core.bi.narrator import narrate

    db = get_db()
    node = await db[JV_NODES].find_one({
        "$or": [
            {"vat": company.strip()},
            {"name": {"$regex": company, "$options": "i"}},
        ]
    })
    if not node:
        return {"error": "Δεν βρέθηκε εταιρεία στο δίκτυο κοινοπραξιών."}
    vat = node["vat"]
    edges = await db[JV_EDGES].find(
        {"$or": [{"a_vat": vat}, {"b_vat": vat}]}
    ).sort("weight", -1).limit(25).to_list(None)
    partners: list[dict[str, Any]] = []
    for e in edges:
        other = e["a_vat"] if e["b_vat"] == vat else e["b_vat"]
        partners.append({
            "vat": other,
            "name": _display_name(e["a_name"] if e["b_vat"] == vat else e["b_name"]),
            "joint_contracts": e.get("weight"),
            "common_orgs": [_display_name(o) for o in (e.get("common_orgs") or [])],
            "common_cpvs": e.get("common_cpvs") or [],
        })
    narrative = None
    if partners:
        narrative = await narrate("jv", {
            "company": node["name"],
            "partners": [
                {"partner": p["name"], "joint_contracts": p["joint_contracts"],
                 "common_orgs": p["common_orgs"][:5]}
                for p in partners[:6]
            ],
        })
    return {
        "company": _display_name(node.get("name") or ""),
        "vat": vat,
        "contract_count": node.get("contract_count"),
        "partners": partners,
        "narrative": narrative,
    }


# ── 6. Περιοριστικότητα προδιαγραφών (AI) ───────────────────────────────────

@router.get("/restrictiveness")
async def restrictiveness(
    adam: str = Query(min_length=5, max_length=40),
    _: User = Depends(get_current_user),
    _plan: User = Depends(require_bi_report("restrictiveness")),
) -> dict[str, Any]:
    """«Πόσο στενές είναι οι προδιαγραφές;» — AI διαβάζει τη διακήρυξη,
    μετράμε πόσοι προμηθευτές έχουν ιστορικά κερδίσει με αντίστοιχα CPV.

    Ουδέτερη διατύπωση («πλάτος ανταγωνισμού»), ποτέ αξιολογικές κρίσεις.
    """
    from backend.core.bi.narrator import narrate
    from backend.core.web.local_fetch import fetch_web_text_async
    from backend.core.ai.llm_client import get_llm_client

    db = get_db()
    settings = get_settings()
    contract = await db.kimdis_contracts.find_one(
        {"adam": adam},
        {"adam": 1, "title": 1, "organization_name": 1, "objects": 1,
         "contract_budget": 1, "total_cost_without_vat": 1, "contractors": 1},
    )
    if not contract:
        return {"error": "Δεν βρέθηκε σύμβαση με αυτό το ΑΔΑΜ στο ΚΗΜΔΗΣ."}

    # 1) Ντετερμινιστικό μέρος: πλάτος ανταγωνισμού ανά CPV (24 μήνες)
    cpvs = sorted({cpv for o in (contract.get("objects") or []) for cpv in o.get("cpvs", [])})
    cpv6s = sorted({c[:6] for c in cpvs})
    now = datetime.now(UTC)
    width_rows = await db[MARKET_SHARE].find(
        {"cpv": {"$in": cpvs}, "year": {"$gte": now.year - 2}},
        {"cpv": 1, "vat_number": 1, "organization_name": 1},
    ).to_list(None)
    winners_per_cpv: dict[str, set[str]] = {}
    orgs_per_cpv: dict[str, set[str]] = {}
    for w in width_rows:
        winners_per_cpv.setdefault(w["cpv"], set()).add(w["vat_number"])
        orgs_per_cpv.setdefault(w["cpv"], set()).add(w["organization_name"])
    cpv_stats = [
        {
            "cpv": c,
            "winners_last_24m": len(winners_per_cpv.get(c, set())),
            "orgs_last_24m": len(orgs_per_cpv.get(c, set())),
        }
        for c in cpvs
    ]
    min_winners = min((s["winners_last_24m"] for s in cpv_stats), default=0)

    # 2) AI μέρος: εξαγωγή προδιαγραφών από το κείμενο της διακήρυξης
    text = ""
    auction_adam = (contract.get("refs") or {}).get("auction_adam")
    lookup_or = [{"refs.contract_adam": adam}, {"source_id": adam}]
    if auction_adam:
        lookup_or += [{"refs.auction_adam": auction_adam}, {"source_id": auction_adam}]
    tender = await db.tenders.find_one(
        {"$or": lookup_or},
        {"enriched_text": 1, "description": 1, "url": 1, "title": 1},
    )
    if tender:
        text = tender.get("enriched_text") or tender.get("description") or ""
    if len(text) < 400 and tender and tender.get("url"):
        try:
            text = await fetch_web_text_async(tender["url"], timeout=60.0) or ""
        except Exception:  # noqa: BLE001
            text = ""

    ai_analysis: dict[str, Any] | None = None
    if len(text) >= 400:
        client = get_llm_client()
        prompt = (
            "Διάβασε το κείμενο διακήρυξης δημόσιας σύμβασης και βγάλε ΜΟΝΟ JSON:\n"
            '{"brand_references": ["επωνυμίες/μοντέλα που αναφέρονται ρητά"], '
            '"sole_supplier_signals": ["ρήτρες που δείχνουν πολύ στενές προδιαγραφές, '
            'π.χ. αναφορά σε συγκεκριμένο κατασκευαστή, μοναδικό διανομέα, ταυτόσημες '
            'προδιαγραφές με συγκεκριμένο προϊόν"], "generic_requirements": true/false, '
            '"summary": "1 πρόταση"}. Αν δεν βλέπεις τέτοια, κενές λίστες.\n\n'
            f"ΚΕΙΜΕΝΟ (τμήμα):\n{text[:30000]}"
        )
        try:
            resp = await client.chat.completions.create(
                model="deepseek-flash",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=1500,
                response_format={"type": "json_object"},
                extra_body={"thinking": {"type": "disabled"}},
            )
            import json as _json
            ai_analysis = _json.loads(resp.choices[0].message.content or "{}")
        except Exception as exc:  # noqa: BLE001
            logger.warning("restrictiveness AI failed (fail-closed): {}", exc)

    brands = (ai_analysis or {}).get("brand_references") or []
    sole_signals = (ai_analysis or {}).get("sole_supplier_signals") or []

    # 3) Σύνθεση σκορ 0-100 (100 = πολύ στενό)
    score = 0
    if min_winners == 0:
        score += 10
    elif min_winners == 1:
        score += 55
    elif min_winners == 2:
        score += 30
    elif min_winners <= 4:
        score += 10
    score += min(30, 15 * len(brands))
    score += min(25, 25 * len(sole_signals))
    score = min(100, score)

    payload = {
        "title": contract.get("title"),
        "authority": contract.get("organization_name"),
        "cpv_stats": cpv_stats,
        "brand_references": brands,
        "sole_supplier_signals": sole_signals,
        "score": score,
    }
    narrative = await narrate("restrictiveness", payload)
    return {
        "adam": adam,
        "title": contract.get("title"),
        "authority": contract.get("organization_name"),
        "budget_eur": contract.get("contract_budget"),
        "final_eur": contract.get("total_cost_without_vat"),
        "cpv_stats": cpv_stats,
        "min_winners_last_24m": min_winners,
        "brand_references": brands,
        "sole_supplier_signals": sole_signals,
        "restrictiveness_score": score,
        "narrative": narrative,
        "has_full_text": len(text) >= 400,
    }


@router.get("/outcome-benchmark")
async def outcome_benchmark(
    cpv: str = Query(min_length=6, max_length=30),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Benchmark έκβασης κατηγορίας — ΞΕΚΛΕΙΔΩΝΕΤΑΙ μόνο με συνεισφορά.

    Ο παρονομαστής: τα outcomes των πελατών (ηττημένες προσφορές που το
    ΚΗΜΔΗΣ δεν δημοσιεύει). Ρητή ανταλλαγή: βλέπεις το benchmark μόνο αν
    έχεις καταχωρίσει τουλάχιστον ένα δικό σου αποτέλεσμα.
    """
    from backend.db.repositories import bid_outcome_repo

    await bid_outcome_repo.ensure_indexes()
    contributed = await bid_outcome_repo.count_for_user(user.id)
    digits = "".join(ch for ch in cpv if ch.isdigit())[:6]
    if contributed < 1:
        return {
            "locked": True,
            "message": "Καταχώρισε τουλάχιστον ένα αποτέλεσμα προσφοράς για να ξεκλειδώσεις το benchmark της κατηγορίας.",
        }
    benchmark = await bid_outcome_repo.benchmark_for_cpv(digits, exclude_user=user.id)
    benchmark["contributed"] = contributed
    return benchmark
