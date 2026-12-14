"""Company Discovery — ΑΦΜ → «ποιος είσαι» (ΓΕΜΗ + web + LLM, ΜΕ ΠΗΓΕΣ).

Η αλυσίδα που κάνει τους blockers «δεν το δήλωσες» ≠ «δεν το έχεις»:
1. ΑΦΜ (validation mod-11 — ίδιος κώδικας με το register)
2. ΓΕΜΗ: επωνυμία, έδρα, ΚΑΔ, νομική μορφή, κεφάλαιο (deterministic!)
3. Στοχευμένα web searches: ισολογισμοί/τζίρος · ISO · δημόσια έργα
4. LLM extraction — ΑΥΣΤΗΡΑ με αποχή: ό,τι δεν τεκμηριώνεται → null/[]
   (ΠΟΤΕ εικασίες — ο κανόνας «τίμια αποχή» του συστήματος)
5. Company card με ΠΗΓΕΣ (URLs) → `company_cards` (key: afm — shared!)

Χρήσεις: register trigger (background) · «🔍 Ανακάλυψη» στο προφίλ ·
Κάλχας tool · eligibility flow (ο blocker που ΔΕΝ δηλώθηκε παύει να είναι
«NO-BID» — γίνεται «ανέβασέ το»).
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any

from loguru import logger

COLLECTION = "company_cards"
MAX_PER_QUERY = 4
MAX_SOURCES = 12
_tasks: set[asyncio.Task] = set()


def _now() -> datetime:
    return datetime.now(timezone.utc)


_LEGAL_FORMS = re.compile(
    r"\b(ΑΝΩΝΥΜΗ ΕΤΑΙΡΕΙΑ|Α\.?Ε\.?|Ε\.?Π\.?Ε\.?|Ι\.?Κ\.?Ε\.?|"
    r"ΜΟΝΟΠΡΟΣΩΠΗ|ΕΤΑΙΡΕΙΑ ΠΕΡΙΩΡΙΣΜΕΝΗΣ ΕΥΘΥΝΗΣ|Ο\.?Ε\.?|"
    r"ΑΝΩΝΥΜΗ|ΕΤΑΙΡΕΙΑ)\b",
    re.IGNORECASE)


def best_query_name(gemi_doc: dict[str, Any]) -> str:
    """Σύντομο αναγνωρίσιμο όνομα για web searches.

    Τα search engines αποτυγχάνουν σε τεράστια quoted strings
    («NOVA INFORMATION AND COMMUNICATION TECHNOLOGIES ΑΝΩΝΥΜΗ ΕΤΑΙΡΕΙΑ»!)
    → προτιμάμε τον διακριτικό τίτλο του ΓΕΜΗ («NOVA ICT»), αλλιώς το
    όνομα χωρίς νομικές μορφές, κομμένο σε 5 tokens.
    """
    for t in (gemi_doc.get("titles") or []):
        t = str(t or "").strip()
        if 2 < len(t) <= 40:
            return t
    name = str(gemi_doc.get("name") or "").strip()
    if not name:
        return ""
    name = _LEGAL_FORMS.sub(" ", name)
    name = re.sub(r"\s+", " ", name).strip(" ,.-")
    tokens = name.split()
    return " ".join(tokens[:5]) if tokens else ""


def build_queries(name: str) -> list[str]:
    """Στοχευμένα ερωτήματα — ένα ανά «κενό» του eligibility."""
    base = (name or "").strip()
    if not base:
        return []
    return [
        f'"{base}" ισολογισμός κύκλος εργασιών τζίρος',
        f'"{base}" ISO 27001 ISO 9001 πιστοποιητικό',
        f'"{base}" έργα δημόσιος τομέας ανάδοχος σύμβαση',
    ]


_SYSTEM = (
    "Είσαι ερευνητής εταιρικών στοιχείων για ελληνικές επιχειρήσεις. "
    "Λαμβάνεις αποτελέσματα web search και εξάγεις ΜΟΝΟ ό,τι "
    "ΤΕΚΜΗΡΙΩΝΕΤΑΙ ΡΗΤΑ στα snippets. ΠΟΤΕ δεν εικάζεις, δεν "
    "συμπληρώνεις από τη γνώση σου, δεν μαντεύεις ποσά ή πιστοποιητικά. "
    "Ό,τι δεν βρίσκεται → null ή κενή λίστα. Απαντάς ΜΟΝΟ JSON."
)

_USER = """ΕΤΑΙΡΕΙΑ (από ΓΕΜΗ):
- Επωνυμία: {name}
- ΑΦΜ: {afm}
- ΚΑΔ: {kad}
- Έδρα: {city}
- Σκοπός (απόσπασμα): {objective}

ΑΠΟΤΕΛΕΣΜΑΤΑ ΑΝΑΖΗΤΗΣΗΣ:
{results}

Εξήγαγε JSON (κάθε πεδίο ΜΟΝΟ αν τεκμηριώνεται στα αποτελέσματα):
{{
 "sector": "κλάδος δραστηριότητας (π.χ. 'πληροφορική / system integrator') ή null",
 "size_note": "μέγεθος (π.χ. 'μεγάλη — 300+ εργαζόμενοι') ή null",
 "revenue_note": "τελευταίος γνωστός κύκλος εργασιών με έτος (π.χ. '2024: 45 εκ. €') ή null",
 "certifications": ["ISO 9001", "ISO 27001"],
 "public_projects": ["σύντομη τεκμηριωμένη περιγραφή έργου (μέγιστο 5)"],
 "notes": "1-2 σειρές άλλα σημαντικά (εταιρική σχέση, δραστηριότητα) ή null",
 "confidence": 0.0
}}
"""


def parse_facts(data: Any) -> dict[str, Any]:
    """Καθαρισμός LLM εξόδου — ανθεκτικό σε σκουπίδια (pure, testable)."""
    if not isinstance(data, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ("sector", "size_note", "revenue_note", "notes"):
        v = data.get(key)
        out[key] = str(v).strip()[:300] if isinstance(v, str) and v.strip() else None
    certs = data.get("certifications")
    out["certifications"] = [
        str(c).strip()[:60] for c in (certs or [])
        if isinstance(c, (str, int)) and str(c).strip()
    ][:10] if isinstance(certs, list) else []
    projects = data.get("public_projects")
    out["public_projects"] = [
        str(p).strip()[:200] for p in (projects or [])
        if isinstance(p, str) and p.strip()
    ][:5] if isinstance(projects, list) else []
    try:
        out["confidence"] = max(0.0, min(1.0, float(data.get("confidence") or 0)))
    except (TypeError, ValueError):
        out["confidence"] = 0.0
    return out


async def _extract_facts(gemi: dict[str, Any], afm: str,
                         results: list[dict[str, Any]]) -> dict[str, Any]:
    """LLM extraction — fail-soft (χωρίς LLM → κενά facts, το card ζει)."""
    if not results:
        return {}
    lines = []
    for r in results[:MAX_PER_QUERY * 3]:
        title = str(r.get("title") or "")[:120]
        content = str(r.get("content") or r.get("snippet") or "")[:280]
        lines.append(f"- {title} :: {content}")
    prompt = _USER.format(
        name=gemi.get("name") or "—", afm=afm,
        kad=", ".join(str(k) for k in (gemi.get("kad") or [])[:8]) or "—",
        city=gemi.get("city") or gemi.get("municipality") or "—",
        objective=(gemi.get("objective") or "—")[:300],
        results="\n".join(lines),
    )
    try:
        from backend.core.ai.json_utils import loads_lenient
        from backend.core.ai.llm_client import (
            NO_THINKING, estimate_cost_eur, get_llm_client)
        from backend.config import get_settings

        model = get_settings().llm_model_chat
        client = get_llm_client()
        resp = await asyncio.wait_for(
            client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": _SYSTEM},
                          {"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.0,
                max_tokens=1200,
                extra_body=NO_THINKING,
            ),
            timeout=60.0,
        )
        data = loads_lenient(resp.choices[0].message.content or "")
        usage = getattr(resp, "usage", None)
        cost = estimate_cost_eur(
            model, getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0)
        logger.info("discovery: extraction για ΑΦΜ {} — κόστος €{:.4f}",
                    afm, cost)
        return parse_facts(data)
    except Exception as exc:  # noqa: BLE001 — fail-soft
        logger.warning("discovery: extraction failed [{}]: {}", afm, exc)
        return {}


async def discover_company(
    db: Any, afm: str, *, user_id: Any = None, force: bool = False,
) -> dict[str, Any]:
    """Η πλήρης αλυσίδα. Idempotent (upsert ανά ΑΦΜ) — ασφαλές σε retry."""
    from backend.core.company_bi.vat_flow import (
        is_valid_greek_vat, normalize_vat)

    vat = normalize_vat(afm)
    if not vat or not is_valid_greek_vat(vat):
        return {"ok": False, "error": "invalid_afm"}

    existing = await db[COLLECTION].find_one({"afm": vat})
    if existing and not force and existing.get("facts"):
        # Φρέσκο καρτέλα (30 μέρες) → cached απάντηση.
        age = _now() - (existing.get("discovered_at") or _now())
        if age.days < 30:
            return {"ok": True, "cached": True, **{
                k: existing.get(k) for k in (
                    "afm", "name", "gemi", "facts", "sources",
                    "discovered_at")}}

    # 1) ΓΕΜΗ (deterministic — η ραχοκοκαλιά)
    gemi_doc: dict[str, Any] = {}
    try:
        from backend.core.investsense import gemi as gemi_client

        raw = await gemi_client.get_company_by_afm(vat)
        if raw:
            gemi_doc = gemi_client.normalize_company(raw)
    except Exception as exc:  # noqa: BLE001
        logger.warning("discovery: ΓΕΜΗ failed [{}]: {}", vat, exc)

    # 2) Web searches — με ΣΥΝΤΟΜΟ αναγνωρίσιμο όνομα (όχι το τεράστιο!)
    results: list[dict[str, Any]] = []
    try:
        from backend.core.fundsense.websearch import search_web

        qname = best_query_name(gemi_doc)
        for q in build_queries(qname):
            rows, _ = await search_web(q, top_n=MAX_PER_QUERY)
            results.extend(rows or [])
    except Exception as exc:  # noqa: BLE001
        logger.warning("discovery: search failed [{}]: {}", vat, exc)

    # dedupe sources
    seen_urls: set[str] = set()
    sources: list[str] = []
    for r in results:
        url = str(r.get("url") or r.get("href") or "")
        if url and url not in seen_urls:
            seen_urls.add(url)
            sources.append(url)
        if len(sources) >= MAX_SOURCES:
            break

    # 3) LLM extraction (fail-soft)
    facts = await _extract_facts(gemi_doc, vat, results)

    card = {
        "afm": vat,
        "name": gemi_doc.get("name") or None,
        "gemi": gemi_doc or None,
        "facts": facts,
        "sources": sources,
        "discovered_at": _now(),
    }
    await db[COLLECTION].update_one(
        {"afm": vat},
        {"$set": card,
         "$addToSet": {"requested_by": user_id} if user_id else {},
         "$setOnInsert": {"created_at": _now()}},
        upsert=True)
    logger.info("discovery: card για ΑΦΜ {} — {} πηγές, εμπιστοσύνη {:.2f}",
                vat, len(sources), facts.get("confidence") or 0)
    return {"ok": True, "cached": False, **card}


async def get_card(db: Any, afm: str | None) -> dict[str, Any]:
    """Διαβάζει το card — για API/Κάλχα (χωρίς discovery)."""
    from backend.core.company_bi.vat_flow import normalize_vat

    vat = normalize_vat(afm)
    if not vat:
        return {"found": False}
    doc = await db[COLLECTION].find_one({"afm": vat})
    if not doc:
        return {"found": False, "afm": vat}
    doc.pop("_id", None)
    # ObjectIds δεν είναι JSON-serializable (500 στο FastAPI!) — καθάρισμα.
    doc.pop("requested_by", None)
    return {"found": True, **doc}


async def _run_discovery(user_id: Any, vat: str) -> None:
    try:
        from backend.db.mongo import get_db

        await discover_company(get_db(), vat, user_id=user_id)
    except Exception as exc:  # noqa: BLE001 — background, ποτέ δεν σπάει τη ροή
        logger.warning("discovery background failed [{}]: {}", vat, exc)


def schedule_company_discovery(user_id: Any, vat: str) -> None:
    """Fire-and-forget στο register — ίδιο pattern με το vat harvest."""
    try:
        task = asyncio.get_running_loop().create_task(
            _run_discovery(user_id, vat))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    except RuntimeError:
        logger.debug("company discovery skipped — no running loop")
