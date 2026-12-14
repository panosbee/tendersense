"""Entity Graph Unification (Φάση Γ #3 — Aladdin DNA: «one object!»).

ΕΝΑ computable object ανά εταιρεία που ενώνει: identity + risk (direction +
Bayes!) + factors + propagation (awards graph!) + concepts + financials!
«one object → many calculations → many workflows» (η αρχή του Aladdin!).

Κάθε section = fail-safe (ΠΟΤΕ δεν σκάει το object!) + coverage report
(τι λείπει = honest!). Cached 300s (ttl in-process).
"""
from __future__ import annotations

from typing import Any

CACHE_TTL = 300.0
DISCLAIMER = ("Ενοποιημένο object από δημόσια δεδομένα (ΔΙΑΥΓΕΙΑ/ΚΗΜΔΗΣ/ΓΕΜΗ/"
              "signals). Κάθε section φέρει την πηγή του — missing = δεν "
              "υπάρχει, όχι μηδέν!")


def coverage_report(sections: dict[str, Any]) -> dict[str, Any]:
    """Pure: ποια sections ζουν (testable!)."""
    alive = [k for k, v in sections.items() if v not in (None, {}, [])]
    missing = [k for k, v in sections.items() if v in (None, {}, [])]
    total = len(sections) or 1
    return {
        "score": round(len(alive) / total, 2),
        "available": sorted(alive),
        "missing": sorted(missing),
    }


async def _hub_stats(db: Any, name: str) -> dict[str, Any] | None:
    """Propagation fingerprint: φορείς-πελάτες + € (awards graph!)."""
    import re as _re

    nm = str(name or "").strip()
    if len(nm) < 6:
        return None
    pipeline = [
        {"$match": {"contractor_name": {"$regex": _re.escape(nm[:40]),
                                        "$options": "i"},
                    "organization_id": {"$ne": None}}},
        {"$group": {"_id": "$organization_id",
                    "total": {"$sum": "$amount_eur"},
                    "n": {"$sum": 1}}},
        {"$sort": {"total": -1}},
        {"$limit": 10},
    ]
    authorities: list[dict[str, Any]] = []
    total = 0.0
    async for d in db["awards"].aggregate(pipeline):
        amt = float(d.get("total") or 0)
        total += amt
        authorities.append({"authority_id": str(d["_id"]),
                            "total_eur": round(amt, 2)})
    if not authorities:
        return None
    return {"authorities_count": len(authorities),
            "total_awards_eur": round(total, 2),
            "top_authorities": authorities[:5],
            "is_hub": len(authorities) >= 3}


async def build_entity(db: Any, key: str) -> dict[str, Any] | None:
    """ΤΟ ΕΝΙΑΙΟ OBJECT — «computable representation of reality»."""
    from backend.core.investsense.companies import get_company

    doc = await get_company(db, key)
    if doc is None:
        return None
    name = str(doc.get("name") or "")
    afm = str(doc.get("contractor_afm") or doc.get("afm") or "").strip()

    sections: dict[str, Any] = {
        "identity": {
            "key": doc.get("key"), "name": name, "afm": afm or None,
            "roles": doc.get("roles"),
            "signals_count": doc.get("signals_count"),
            "ma_count": doc.get("ma_count"),
            "sources": doc.get("sources"),
            "first_seen": doc.get("first_seen"),
            "last_seen": doc.get("last_seen"),
        },
        "risk": None, "factors": None, "propagation": None,
        "financials": None, "signals": None,
    }

    # ── risk (direction + deterministic probability — ΧΩΡΙΣ store!) ──
    try:
        from backend.core.investsense.risk_direction import \
            company_risk_direction

        rd = await company_risk_direction(db, key)
        if rd:
            sections["risk"] = {
                "level": rd.get("level"), "label": rd.get("level_label"),
                "flags": [{"code": f.get("code"), "label": f.get("label")}
                          for f in (rd.get("flags") or [])],
                "inputs": rd.get("inputs"),
            }
    except Exception:  # noqa: BLE001
        pass

    # ── factors (+ concepts!) ──
    try:
        from backend.core.investsense.factors import company_factor_profile

        fp = await company_factor_profile(db, key)
        if fp:
            sections["factors"] = {
                "exposures": fp.get("exposures"),
                "concepts": fp.get("concepts"),
                "coverage": fp.get("coverage"),
            }
    except Exception:  # noqa: BLE001
        pass

    # ── propagation (hub fingerprint!) ──
    try:
        sections["propagation"] = await _hub_stats(db, name)
    except Exception:  # noqa: BLE001
        pass

    # ── financials (ΓΕΜΗ!) ──
    if len(afm) == 9:
        try:
            fin = await db["invest_financials"].find_one(
                {"afm": afm}, sort=[("year", -1)])
            if fin:
                sections["financials"] = {
                    "year": fin.get("year"),
                    "revenue": ((fin.get("statements") or {}).get("income")
                                or {}).get("revenue"),
                    "ratios": fin.get("ratios"),
                }
        except Exception:  # noqa: BLE001
            pass

    # ── signals (δείκτες!) ──
    sigs = doc.get("signals") or []
    if sigs:
        sections["signals"] = {
            "count": len(sigs),
            "recent": [{"title": str(s.get("title"))[:140],
                        "stage": s.get("stage"), "date": s.get("date"),
                        "budget_eur": s.get("budget_eur")}
                       for s in sigs[:5]],
        }

    coverage = coverage_report(sections)
    return {
        "entity": sections["identity"],
        "sections": {k: v for k, v in sections.items() if k != "identity"},
        "coverage": coverage,
        "note": ("Ένα object, όλα τα attributes (Aladdin DNA): risk+factors+"
                 "propagation+financials+signals! missing = δεν υπάρχει "
                 "δεδομένο — όχι μηδέν!"),
        "disclaimer": DISCLAIMER,
    }


async def build_entity_cached(db: Any, key: str) -> dict[str, Any] | None:
    """Cached 300s (in-process!) — fail-through στο live."""
    from backend.core.ttl_cache import ttl_get, ttl_set

    ck = f"entity360:{key}"
    cached = ttl_get(ck)
    if cached is not None:
        return cached
    out = await build_entity(db, key)
    if out is not None:
        ttl_set(ck, out, CACHE_TTL)
    return out
