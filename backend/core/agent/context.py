"""Surface-aware Κάλχας context.

Ο ίδιος χρήστης μπορεί να είναι ταυτόχρονα:
  • supplier (κατάλογος Byte, ΑΦΜ 094265075) στο TenderSense, και
  • advisor (org Ideal Holdings, χαρτοφυλάκιο) στο InvestSense.

Το context ΔΕΝ πρέπει να βγαίνει μόνο από το users.company_name. Βγαίνει
από το surface/page/entity της συνομιλίας:
  tendersense → supplier subject (κατάλογος/ΑΦΜ)
  investsense → advisor org/portfolio
  company_bi  → company-level (ΑΦΜ χρήστη)
  fundsense   → advisor/institution
  authority   → authority name/ΑΦΜ
  admin       → platform
"""
from __future__ import annotations

import re
from contextvars import ContextVar
from typing import Any

from bson import ObjectId

from backend.db.mongo import get_db
from backend.db.repositories import organization_repo

# Το τρέχον context του chat turn — διαβάζεται από τα tools.
chat_context: ContextVar[dict[str, Any]] = ContextVar(
    "chat_context", default={})

SURFACES = ("tendersense", "investsense", "company_bi", "fundsense",
            "authority", "admin")

# Paths που ΔΕΝ είναι supplier TenderSense.
_INVEST_PREFIXES = ("/investsense", "/portfolio")
_OTHER_PREFIXES = (
    ("/company-bi", "company_bi"),
    ("/fundsense", "fundsense"),
    ("/authority", "authority"),
    ("/admin", "admin"),
    ("/darkroom", "admin"),
)


def surface_from_path(path: str | None) -> str | None:
    p = (path or "").split("?")[0].split("#")[0].rstrip("/") or "/"
    for prefix, surface in _OTHER_PREFIXES:
        if p == prefix or p.startswith(prefix + "/"):
            return surface
    for prefix in _INVEST_PREFIXES:
        if p == prefix or p.startswith(prefix + "/"):
            return "investsense"
    if p == "/chat":
        return None
    return "tendersense"


def _clean_entity(entity: Any) -> dict[str, Any] | None:
    if not isinstance(entity, dict):
        return None
    etype = str(entity.get("type") or entity.get("kind") or "").strip()[:20]
    eid = str(entity.get("id") or entity.get("vat") or "").strip()[:80]
    name = str(entity.get("name") or "").strip()[:160]
    vat = re.sub(r"\D", "", str(
        entity.get("vat") or entity.get("afm") or ""))[:9]
    if not (etype or eid or name or vat):
        return None
    return {"type": etype or None, "id": eid or None,
            "name": name or None, "vat": vat or None}


async def _company_name_for_vat(db: Any, vat: str | None) -> str | None:
    if not vat:
        return None
    try:
        mc = await db["market_companies"].find_one({"vat": vat}, {"name": 1})
        if mc and mc.get("name"):
            return str(mc["name"])
        cc = await db["company_cards"].find_one(
            {"afm": vat}, {"name": 1, "name_el": 1})
        if cc:
            return str(cc.get("name_el") or cc.get("name") or "") or None
        q = await db["market_quotes"].find_one(
            {"afm": vat}, {"name": 1})
        if q and q.get("name"):
            return str(q["name"])
    except Exception:  # noqa: BLE001
        pass
    return None


async def _org_portfolio_names(db: Any, org_id: Any,
                               limit: int = 25) -> list[str]:
    """Portfolio + group entity names για advisor context (dedup)."""
    names: list[str] = []
    try:
        async for p in db["invest_portfolio_items"].find(
                {"org_id": org_id}, {"name": 1}).limit(limit):
            nm = str(p.get("name") or "").strip()
            if nm and nm not in names:
                names.append(nm)
    except Exception:  # noqa: BLE001
        pass
    try:
        async for g in db["group_entities"].find(
                {"org_id": org_id}, {"name": 1}).limit(limit):
            nm = str(g.get("name") or "").strip()
            if nm and nm not in names:
                names.append(nm)
    except Exception:  # noqa: BLE001
        pass
    return names[:limit]


async def _supplier_vat(db: Any, user_id: ObjectId,
                        user_doc: dict[str, Any]) -> str | None:
    vat = re.sub(r"\D", "", str(user_doc.get("vat_number") or ""))[:9]
    if vat:
        return vat
    try:
        prof = await db["supplier_profile"].find_one(
            {"user_id": user_id}, {"vat_number": 1})
        vat = re.sub(r"\D", "", str((prof or {}).get("vat_number") or ""))[:9]
        return vat or None
    except Exception:  # noqa: BLE001
        return None


async def resolve_chat_context(
    db: Any,
    user_id: ObjectId,
    *,
    surface: str | None = None,
    path: str | None = None,
    entity: Any = None,
    org_id: Any = None,
) -> dict[str, Any]:
    user_doc = await db["users"].find_one(
        {"_id": user_id},
        {"role": 1, "company_name": 1, "vat_number": 1,
         "authority_name": 1, "authority_afm": 1, "segment": 1,
         "is_admin": 1},
    ) or {}
    role = str(user_doc.get("role") or "supplier")
    ent = _clean_entity(entity)
    surface = str(surface or "").strip().lower() if surface else None
    if surface not in SURFACES:
        surface = surface_from_path(path)
    if not surface:
        surface = None

    is_admin = bool(user_doc.get("is_admin"))
    # ΜΗΝ εμπιστεύεσαι το client-supplied surface για privileged contexts.
    if surface == "admin" and not is_admin:
        surface = "tendersense"
    if surface == "authority" and role != "public_authority":
        surface = "admin" if is_admin else "tendersense"

    # Authority wins over any page context.
    if role == "public_authority":
        name = str(user_doc.get("authority_name")
                   or user_doc.get("company_name") or "").strip()
        afm = str(user_doc.get("authority_afm") or "").strip()
        return {
            "surface": "authority", "mode": "authority",
            "subject_name": name or "Δημόσιος φορέας",
            "subject_vat": afm or None,
            "label": (name or "Δημόσιος φορέας")
                     + (f" (ΑΦΜ {afm})" if afm else ""),
            "entity": ent, "org": None, "portfolio": [],
            "catalog_products": 0,
            "note": "Authority context — μιλάς για τον φορέα, όχι για supplier/advisory.",
        }

    orgs = await organization_repo.list_orgs_for_user(user_id)
    if org_id is not None:
        org = next((o for o in orgs
                    if str(o.get("_id")) == str(org_id)), None)
    else:
        org = next((o for o in orgs if o.get("edition") == "advisor"),
                   orgs[0] if orgs else None)
    is_advisor_org = bool(org and org.get("edition") == "advisor")
    if surface == "investsense" and not is_advisor_org:
        surface = "admin" if is_admin else "tendersense"

    if surface == "admin":
        return {
            "surface": "admin", "mode": "admin",
            "subject_name": "TenderSense Platform",
            "subject_vat": None, "label": "TenderSense Platform (admin)",
            "entity": ent, "org": None, "portfolio": [],
            "catalog_products": 0,
            "note": "Platform admin context — μην προβάλλεις tenant δεδομένα χωρίς impersonation.",
        }

    if surface == "investsense" or (surface == "fundsense" and is_advisor_org):
        mode = "advisor" if surface == "investsense" else "fundsense"
        org_name = str((org or {}).get("name") or
                       user_doc.get("company_name") or "").strip()
        portfolio: list[str] = []
        if org:
            portfolio = await _org_portfolio_names(db, org["_id"])
        subject_name = org_name or "Advisory org"
        subject_vat = None
        label = subject_name
        if ent and (ent.get("vat") or ent.get("name")):
            ename = ent.get("name") or await _company_name_for_vat(
                db, ent.get("vat"))
            evat = ent.get("vat")
            if ename or evat:
                subject_name = ename or subject_name
                subject_vat = evat
                label = subject_name + (f" (ΑΦΜ {evat})" if evat else "")
        return {
            "surface": surface, "mode": mode,
            "subject_name": subject_name, "subject_vat": subject_vat,
            "label": label, "entity": ent,
            "org": {"name": org_name, "slug": (org or {}).get("slug"),
                    "id": str(org["_id"]) if org else None},
            "org_id": org["_id"] if org else None,
            "portfolio": portfolio, "catalog_products": 0,
            "note": ("Advisor context — χαρτοφυλάκιο/επενδύσεις. "
                     "ΜΗΝ χρησιμοποιείς supplier catalog/bid logic."),
        }

    if surface == "company_bi":
        mode = "company_bi"
    elif surface == "fundsense":
        mode = "fundsense"
    else:
        # tendersense ή /chat: supplier εκτός αν advisor-only (χωρίς catalog/vat)
        catalog_count = await db["catalogs"].count_documents(
            {"user_id": user_id, "active": True, "deleted_at": None})
        supplier_vat = await _supplier_vat(db, user_id, user_doc)
        if (not surface and is_advisor_org and catalog_count == 0
                and not supplier_vat):
            mode = "advisor"
            org_name = str((org or {}).get("name") or "").strip()
            portfolio = (await _org_portfolio_names(db, org["_id"])
                         if org else [])
            return {
                "surface": "chat", "mode": "advisor",
                "subject_name": org_name or "Advisory org",
                "subject_vat": None,
                "label": org_name or "Advisory org",
                "entity": ent,
                "org": {"name": org_name, "slug": (org or {}).get("slug"),
                        "id": str(org["_id"]) if org else None},
                "org_id": org["_id"] if org else None,
                "portfolio": portfolio, "catalog_products": 0,
                "note": "Advisor-only account — δεν υπάρχει supplier catalog.",
            }
        mode = "supplier"

    vat = await _supplier_vat(db, user_id, user_doc)
    if ent and ent.get("vat"):
        vat = ent["vat"]
    name = (ent or {}).get("name") or await _company_name_for_vat(db, vat)
    if not name:
        name = str(user_doc.get("company_name") or "").strip() or "Η εταιρεία σου"
    catalog_count = await db["catalogs"].count_documents(
        {"user_id": user_id, "active": True, "deleted_at": None})
    label = name + (f" (ΑΦΜ {vat})" if vat else "")
    note = (
        "Supplier context — μιλάς για την εταιρεία του καταλόγου. "
        "Ο κατάλογος/matches/bid logic είναι ΔΙΚΑ ΤΗΣ. "
        "ΜΗΝ χρησιμοποιείς advisory/portfolio γλώσσα ή άλλη εταιρεία."
    )
    if mode == "company_bi":
        note = ("Company BI context — company-level ανάλυση για την εταιρεία "
                "του ΑΦΜ. Όχι advisory portfolio.")
    elif mode == "fundsense":
        note = ("FundSense context — χρηματοδοτήσεις/projects για την "
                "εταιρεία. Όχι ακατάλληλο supplier bid logic.")
    return {
        "surface": surface or "tendersense", "mode": mode,
        "subject_name": name, "subject_vat": vat or None,
        "label": label, "entity": ent,
        "org": None, "portfolio": [], "catalog_products": catalog_count,
        "note": note,
    }


def context_block(ctx: dict[str, Any]) -> str:
    """System message που λέει στον LLM ΠΟΙΟΝ εξυπηρετεί."""
    lines = [
        f"ΕΝΕΡΓΟ CONTEXT ({ctx.get('surface')} / {ctx.get('mode')}): "
        f"Μιλάς για {ctx.get('label')}.",
        f"- {ctx.get('note')}",
    ]
    if ctx.get("portfolio"):
        lines.append("- Χαρτοφυλάκιο/σχετικές: "
                     + ", ".join(ctx["portfolio"][:12]))
    if ctx.get("catalog_products"):
        lines.append(f"- Ενεργά catalog products: {ctx['catalog_products']}")
    ent = ctx.get("entity")
    if ent:
        bits = [str(ent.get("type") or ""), str(ent.get("name") or ""),
                f"ΑΦΜ {ent['vat']}" if ent.get("vat") else "",
                f"id {ent['id']}" if ent.get("id") else ""]
        lines.append("- Συγκεκριμένο entity: " +
                     " · ".join(b for b in bits if b.strip()))
    lines.append(
        "- Αν η ερώτηση αφορά άλλη εταιρεία/οργανισμό από το ενεργό context, "
        "ρώτα πριν απαντήσεις. Μην ανακατεύεις contexts.")
    return "\n".join(lines)
