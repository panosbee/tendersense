"""AI Σύμβουλος — evidence-locked στρατηγικές από τα ΔΕΔΟΜΕΝΑ του χρήστη.

Αρχές:
- Καμία εφεύρεση αριθμών: το LLM βλέπει ΜΟΝΟ το context digest και κάθε
  κάρτα πρέπει να πατάει σε στοιχείο του digest.
- Ίδια υποδομή για όλους: με λίγα δεδομένα βγάζει needs_data (τι να
  συμπληρώσει/ανεβάσει) αντί για generic συμβουλές.
- Αποθηκεύεται στο `company_insights` (μία εγγραφή/χρήστη, TTL στο UI).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.core.ai.llm_client import NO_THINKING, get_llm_client
from backend.core.company_bi.service import funnel
from backend.core.company_bi.vat_flow import resolve_user_vat

_MODEL = "deepseek-flash"
COLLECTION = "company_insights"
_TTL_HOURS = 24

_SYSTEM = (
    "Είσαι senior σύμβουλος στρατηγικής δημοσίων συμβάσεων (B2G) στην Ελλάδα. "
    "Μιλάς ΕΛΛΗΝΙΚΑ, σύντομα, επαγγελματικά. "
    "ΚΑΝΟΝΑΣ 1: ΑΠΑΓΟΡΕΥΕΤΑΙ να εφεύρεις αριθμούς ή γεγονότα — χρησιμοποιείς "
    "ΜΟΝΟ ό,τι υπάρχει στο context. Αν κάτι δεν υπάρχει, δεν το αναφέρεις. "
    "ΚΑΝΟΝΑΣ 2: Κάθε κάρτα: finding = συμπέρασμα με αριθμό/γεγονός από το context· "
    "action = συγκεκριμένη επόμενη ενέργεια (τι, πού, πότε). "
    "ΚΑΝΟΝΑΣ 3: Αν λείπουν δεδομένα για ουσιαστική συμβουλή, γέμισε το needs_data "
    "με 2-4 συγκεκριμένα πράγματα που πρέπει να συμπληρώσει/ανεβάσει ο χρήστης. "
    "Απάντησε ΜΟΝΟ με JSON: "
    '{"cards":[{"title":"...","finding":"...","action":"...","evidence":"..."}],'
    '"needs_data":["..."]}'
)


def validate_cards(data: dict[str, Any]) -> dict[str, Any]:
    """Καθαρίζει/όριο στο LLM output — ποτέ σκουπίδια στο UI."""
    cards: list[dict[str, str]] = []
    for raw in (data.get("cards") or [])[:6]:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()[:120]
        finding = str(raw.get("finding") or "").strip()[:400]
        action = str(raw.get("action") or "").strip()[:300]
        evidence = str(raw.get("evidence") or "").strip()[:200]
        if title and finding and action:
            cards.append({"title": title, "finding": finding,
                          "action": action, "evidence": evidence})
    needs = [str(x).strip()[:200] for x in (data.get("needs_data") or [])
             if str(x).strip()][:4]
    return {"cards": cards, "needs_data": needs}


async def build_context(db: Any, user: Any) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    matches = [m async for m in db["matches"].find(
        {"user_id": user.id, "product_deleted_at": None},
        {"user_status": 1, "score": 1, "created_at": 1, "user_feedback_at": 1,
         "tender_deadline": 1, "tender_title": 1, "tender_cpv_codes": 1},
    ).limit(3000)]
    f = funnel(matches)
    upcoming = 0
    for m in matches:
        dl = m.get("tender_deadline")
        if (m.get("user_status") in ("interested", "drafted")
                and isinstance(dl, datetime)):
            d = dl if dl.tzinfo else dl.replace(tzinfo=timezone.utc)
            if now <= d <= now + timedelta(days=30):
                upcoming += 1

    products = [p async for p in db["catalogs"].find(
        {"user_id": user.id, "active": True},
        {"name": 1, "category": 1, "description": 1, "ai_generated_cpv": 1},
    ).limit(40)]
    categories = sorted({(p.get("category") or "").strip() for p in products if p.get("category")})
    products_digest = [
        {"name": (p.get("name") or "")[:80],
         "category": p.get("category"),
         "cpv": (p.get("ai_generated_cpv") or None)}
        for p in products[:20]
    ]

    context: dict[str, Any] = {
        "company": getattr(user, "company_name", None),
        "vat": getattr(user, "vat_number", None),
        "min_contract_floor_eur": getattr(user, "min_contract_value_eur", None),
        "funnel": f,
        "upcoming_deadlines_30d": upcoming,
        "catalog": {
            "products": len(products),
            "categories": categories[:10],
            "sample": products_digest,
        },
    }

    vat = await resolve_user_vat(db, user)
    if vat:
        try:
            from backend.core.company_bi.awards import load_awards

            a = await load_awards(db, vat)
            if a.get("found"):
                context["kimdis_history"] = {
                    "total_contracts": a["total_contracts"],
                    "total_value_eur": a["total_value_eur"],
                    "by_year": a.get("by_year", [])[-3:],
                    "top_cpvs": a.get("top_cpvs", [])[:5],
                    "own_discount_avg": a.get("own_discount_avg"),
                    "market_discount_p50": a.get("market_p50"),
                    "top_authorities": a.get("top_authorities", [])[:5],
                    "competitors": [
                        {"name": c["name"][:60], "contracts": c["contracts"],
                         "share": c.get("share")}
                        for c in (a.get("competitors") or [])[:5]
                    ],
                    "renewals_next_12m": len(a.get("renewals") or []),
                }
        except Exception as exc:  # noqa: BLE001 — το context δεν σκάει ποτέ
            logger.warning("consultant: awards context failed: {}", exc)
    return context


async def generate(db: Any, user: Any, *, force: bool = False) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    existing = await db[COLLECTION].find_one({"user_id": user.id})
    if existing and not force:
        built = existing.get("generated_at")
        if isinstance(built, datetime):
            if built.tzinfo is None:
                built = built.replace(tzinfo=timezone.utc)
            if (now - built) < timedelta(hours=_TTL_HOURS):
                return _payload(existing)

    context = await build_context(db, user)
    prompt = json.dumps(context, ensure_ascii=False, default=str)[:12000]

    client = get_llm_client()
    data: dict[str, Any] | None = None
    for attempt in range(3):
        try:
            resp = await client.chat.completions.create(
                model=_MODEL,
                messages=[
                    {"role": "system", "content": _SYSTEM},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.4,
                max_tokens=1400,
                extra_body=NO_THINKING,
            )
            raw = (resp.choices[0].message.content or "").strip()
            if raw:
                data = json.loads(raw)
                break
        except Exception as exc:  # noqa: BLE001
            logger.warning("consultant: LLM attempt {} failed: {}", attempt + 1, exc)
            await asyncio.sleep(1.5 * (attempt + 1))
    if data is None:
        raise RuntimeError("Ο σύμβουλος δεν απάντησε — δοκιμάστε ξανά.")

    cleaned = validate_cards(data)
    doc = {
        "user_id": user.id,
        "generated_at": now,
        "model": _MODEL,
        **cleaned,
    }
    await db[COLLECTION].update_one(
        {"user_id": user.id}, {"$set": doc}, upsert=True)
    logger.info(
        "consultant: user={} cards={} needs={}",
        user.id, len(cleaned["cards"]), len(cleaned["needs_data"]),
    )
    return {"generated_at": now.isoformat(), **cleaned, "stale": False}


def _payload(doc: dict[str, Any]) -> dict[str, Any]:
    built = doc.get("generated_at")
    age_h = None
    if isinstance(built, datetime):
        if built.tzinfo is None:
            built = built.replace(tzinfo=timezone.utc)
        age_h = round((datetime.now(timezone.utc) - built).total_seconds() / 3600, 1)
        built = built.isoformat()
    return {
        "generated_at": built,
        "cards": doc.get("cards") or [],
        "needs_data": doc.get("needs_data") or [],
        "stale": bool(age_h is not None and age_h > _TTL_HOURS),
    }


async def latest(db: Any, user: Any) -> dict[str, Any] | None:
    doc = await db[COLLECTION].find_one({"user_id": user.id})
    return _payload(doc) if doc else None
