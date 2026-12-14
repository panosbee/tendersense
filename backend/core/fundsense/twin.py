"""FundSense F4b — Organization Twin (declared vs verified).

Declared: `company_capabilities.services[].cpv_codes`, `supplier_profile.regions`
Verified: `awards` (ΚΗΜΔΗΣ) join με ΑΦΜ — πραγματικές αναθέσεις ανά CPV.

Καμία εικασία: κάθε πεδίο φέρει προέλευση· ό,τι δεν υπάρχει μένει κενό και
η αξιολόγηση κάνει abstention (βλ. eligibility.py).
"""
from __future__ import annotations

import re
from typing import Any

_CPV_RX = re.compile(r"(\d{8})")


def cpv_division(code: Any) -> str | None:
    """'72000000-5' → '72'. Επιστρέφει τα 2 πρώτα ψηφία ή None."""
    if code is None:
        return None
    m = _CPV_RX.search(str(code))
    return m.group(1)[:2] if m else None


def _declared_from_capabilities(capabilities: dict[str, Any] | None) -> dict[str, Any]:
    from backend.core.ai.ict_taxonomy import classify_ict_sectors

    divisions: set[str] = set()
    sectors: set[str] = set()
    services = (capabilities or {}).get("services") or []
    keyword_count = 0
    for svc in services:
        if not isinstance(svc, dict):
            continue
        keywords = svc.get("keywords") or []
        keyword_count += len(keywords)
        for raw in svc.get("cpv_codes") or []:
            div = cpv_division(raw)
            if div:
                divisions.add(div)
        text = " ".join([
            str(svc.get("title") or ""),
            str(svc.get("description") or ""),
            " ".join(str(k) for k in keywords),
        ])
        sectors.update(classify_ict_sectors(text, svc.get("cpv_codes")))
    return {
        "services_count": len(services),
        "keywords_count": keyword_count,
        "cpv_divisions": sorted(divisions),
        "sectors": sorted(sectors),
    }


def _declared_from_profile(profile: dict[str, Any] | None) -> dict[str, Any]:
    profile = profile or {}
    return {
        "regions": list(profile.get("regions") or []),
        "kad_codes": list(profile.get("kad_codes") or []),
        "max_contract_eur": profile.get("max_contract_eur"),
    }


def _verified_from_awards(award_rows: list[dict[str, Any]]) -> dict[str, Any]:
    divisions: dict[str, dict[str, Any]] = {}
    total = 0.0
    for a in award_rows:
        div = cpv_division(a.get("cpv"))
        amount = a.get("amount_eur") or a.get("total_eur") or 0
        try:
            amount = float(amount)
        except (TypeError, ValueError):
            amount = 0.0
        total += amount
        if div:
            entry = divisions.setdefault(div, {"count": 0, "amount_eur": 0.0})
            entry["count"] += 1
            entry["amount_eur"] += amount
    return {
        "awards_count": len(award_rows),
        "total_amount_eur": round(total, 2),
        "cpv_divisions": [
            {"division": d, **v}
            for d, v in sorted(divisions.items(),
                               key=lambda kv: -kv[1]["count"])
        ],
    }


def _declared_from_catalogs(catalogs: list[dict[str, Any]] | None
                            ) -> dict[str, Any]:
    """Δηλωμένο σήμα από τον κατάλογο: CPV divisions + ICT sectors."""
    from backend.core.ai.ict_taxonomy import classify_ict_sectors

    divisions: set[str] = set()
    sectors: set[str] = set()
    count = 0
    for product in catalogs or []:
        codes = [str(c) for c in (product.get("ai_generated_cpv") or [])
                 if c]
        codes += [str(c) for c in (product.get("cpv_codes") or []) if c]
        for raw in codes:
            div = cpv_division(raw)
            if div:
                divisions.add(div)
        text = " ".join([
            str(product.get("name") or ""),
            str(product.get("category") or ""),
            " ".join(str(k) for k in
                     (product.get("ai_generated_keywords") or [])),
        ])
        sectors.update(classify_ict_sectors(text, codes))
        count += 1
    return {
        "cpv_divisions": sorted(divisions),
        "sectors": sorted(sectors),
        "catalog_count": count,
    }


def build_twin(
    *,
    capabilities: dict[str, Any] | None,
    profile: dict[str, Any] | None,
    awards: list[dict[str, Any]] | None,
    vat_number: str | None,
    catalogs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    declared = {
        **_declared_from_capabilities(capabilities),
        **_declared_from_profile(profile),
    }
    cat = _declared_from_catalogs(catalogs)
    declared["cpv_divisions"] = sorted(
        set(declared.get("cpv_divisions") or []) | set(cat["cpv_divisions"]))
    declared["sectors"] = sorted(
        set(declared.get("sectors") or []) | set(cat["sectors"]))
    declared["catalog_count"] = cat["catalog_count"]
    verified = _verified_from_awards(awards or [])
    declared_divisions = set(declared["cpv_divisions"])
    verified_divisions = {d["division"] for d in verified["cpv_divisions"]}
    declared_sectors = set(declared.get("sectors") or [])
    return {
        "vat_number": vat_number,
        "declared": {
            "source": "company_capabilities + supplier_profile + catalogs",
            **declared,
        },
        "verified": {
            "source": "awards (ΚΗΜΔΗΣ, join ΑΦΜ)",
            **verified,
        },
        "combined_cpv_divisions": sorted(declared_divisions | verified_divisions),
        "sectors": sorted(declared_sectors),
        "has_any_signal": bool(
            declared_divisions or verified_divisions or declared_sectors
            or declared["services_count"]),
    }


async def load_twin(db: Any, user_id: Any) -> dict[str, Any]:
    from bson import ObjectId

    user = await db["users"].find_one(
        {"_id": ObjectId(str(user_id))}, {"vat_number": 1})
    vat = str((user or {}).get("vat_number") or "").strip() or None

    capabilities = await db["company_capabilities"].find_one(
        {"user_id": ObjectId(str(user_id))})
    profile = await db["supplier_profile"].find_one(
        {"user_id": ObjectId(str(user_id))})

    awards: list[dict[str, Any]] = []
    if vat:
        awards = [a async for a in db["awards"].find(
            {"contractor_afm": {"$in": [vat, int(vat) if vat.isdigit() else vat]}},
            {"cpv": 1, "amount_eur": 1, "issue_date": 1, "organization_label": 1},
        ).limit(5000)]
    catalogs = [p async for p in db["catalogs"].find(
        {"user_id": ObjectId(str(user_id)), "active": True,
         "deleted_at": None},
        {"ai_generated_cpv": 1, "cpv_codes": 1, "name": 1,
         "category": 1, "ai_generated_keywords": 1},
    ).limit(2000)]
    return build_twin(
        capabilities=capabilities, profile=profile, awards=awards,
        vat_number=vat, catalogs=catalogs,
    )
