"""🤖 GEMI Autopilot — ΑΦΜ → ΓΕΜΗ (ΚΑΔ!) → LLM+CPV → ΣΧΕΔΙΟ ΚΑΤΑΛΟΓΟΥ!

Ο χρήστης βλέπει, επιλέγει, εγκρίνει — ΜΟΝΟ drafts (user_approved=False!).
Ο LLM ΔΕΝ εφευρίσκει: διαλέγει CPV ΜΟΝΟ από τα διαθέσιμα του συστήματος
(την αγορά μας!) και προτείνει entries από ΚΑΔ + σκοπό ΓΕΜΗ (facts!).
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from backend.core.ingestion import official_cpv

logger = logging.getLogger(__name__)

_MAX_CPV_HINTS = 60
_MAX_ITEMS = 15

_SYSTEM = (
    "Είσαι αναλυτής δημοσίων συμβάσεων στην Ελλάδα. Με βάση τα ΚΑΔ και τον "
    "σκοπό (ΓΕΜΗ) μιας εταιρείας, φτιάχνεις το ΣΧΕΔΙΟ του καταλόγου "
    "προϊόντων/υπηρεσιών που θα δηλώσει για AI matching σε διαγωνισμούς. "
    "Διαλέγεις CPV ΜΟΝΟ από τη λίστα που σου δίνεται — ΠΟΤΕ δικά σου. "
    "Τα ονόματα στα ελληνικά, συγκεκριμένα (όχι γενικά!). "
    "Output: ΜΟΝΟ έγκυρο JSON array — τίποτα άλλο, χωρίς markdown."
)

def _user_msg(name: str, kad: list[str], objective: str,
              hints: list[dict[str, str]]) -> str:
    return (
        f"ΕΤΑΙΡΕΙΑ: {name}\n"
        f"ΚΑΔ: {', '.join(kad[:12]) or '—'}\n"
        f"ΣΚΟΠΟΣ (ΓΕΜΗ): {(objective or '—')[:500]}\n\n"
        "ΔΙΑΘΕΣΙΜΑ CPV (διάλεξε ΜΟΝΟ από εδώ!):\n"
        + "\n".join(f"- {h['prefix']}: {h['name']}" for h in hints)
        + "\n\nΦτιάξε 5-15 entries ως JSON array:\n"
        '[{"name": "όνομα στα ελληνικά", "kind": "product ή service", '
        '"cpv_codes": ["8ψήφιο ή 2ψήφιο prefix από τη λίστα"], '
        '"keywords": ["λέξη-κλειδί αναζήτησης", "..."], '
        '"description": "1 σύντομη πρόταση"}]'
    )


async def _cpv_hints(db: Any) -> list[dict[str, str]]:
    """Top CPV της αγοράς (intel_market!) με ονόματα (cpv_names!)."""
    out: list[dict[str, str]] = []
    try:
        from backend.core.ai import cpv_names

        await cpv_names.ensure_cpv_cache()
        async for r in db["intel_market"].find(
                {"kind": "cpv_family"},
                {"cpv_prefix": 1, "awards_n": 1, "total_eur": 1},
        ).sort("total_eur", -1).limit(_MAX_CPV_HINTS):
            fam = str(r.get("cpv_prefix") or "").strip()
            if len(fam) < 2:
                continue
            label = ""
            try:
                label = cpv_names.label_for(fam[:8]) or cpv_names.label_for(fam)
            except Exception:  # noqa: BLE001
                pass
            out.append({"prefix": fam[:8], "name": (label or "")[:90]})
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Autopilot] cpv hints failed: %s", exc)
    return out


def _parse_items(raw: str) -> list[dict[str, Any]]:
    """Pure-ish: LLM output → καθαρά drafts (validate στο επίσημο CPV)."""
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("[Autopilot] LLM output not JSON")
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data[:_MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:160]
        if len(name) < 4:
            continue
        kind = str(item.get("kind") or "service").strip().lower()
        if kind not in ("product", "service"):
            kind = "service"
        cpvs = []
        for c in (item.get("cpv_codes") or [])[:6]:
            code = official_cpv.resolve_cpv(str(c))
            # Τα division roots (72000000 / 79000000) ΔΕΝ είναι αρκετά
            # συγκεκριμένα — μένουν κενά και τα καλύπτει το AI matching.
            if code and official_cpv.is_specific_cpv(code) \
                    and code not in cpvs:
                cpvs.append(code)
        kws = [str(k).strip()[:40] for k in (item.get("keywords") or [])
               if str(k).strip()][:8]
        out.append({
            "name": name,
            "kind": kind,
            "cpv_codes": cpvs[:4],
            "keywords": kws,
            "description": str(item.get("description") or "").strip()[:300],
            "selected": True,  # default: όλα επιλεγμένα (ο χρήστης ξετικάρει!)
        })
    return out


async def _ai_fill_missing_cpvs(items: list[dict[str, Any]]) -> int:
    """AI CPV matching για items χωρίς CPV (semantic shortlist + LLM rerank).

    Η απόφαση είναι του AI πάνω στο επίσημο αρχείο CPV· ο άνθρωπος
    επιβεβαιώνει στο review flow. Καμία keyword εικασία.
    """
    missing = [
        it for it in items
        if not any(official_cpv.is_specific_cpv(c)
                   for c in (it.get("cpv_codes") or []))
    ]
    if not missing:
        return 0
    from backend.config import get_settings
    from backend.core.ingestion.cpv_suggester import suggest_cpv
    from backend.models.catalog import ProductDraft

    drafts = []
    skus = []
    for i, it in enumerate(missing, 1):
        sku = f"AUTO-{i:02d}"
        skus.append(sku)
        drafts.append(ProductDraft(
            sku=sku,
            name=str(it.get("name") or "",
                     )[:160],
            category="GEMI Autopilot",
            description=str(it.get("description") or "")[:300],
            ai_generated_keywords=[str(k) for k in
                                   (it.get("keywords") or [])][:8],
        ))
    try:
        res = await suggest_cpv(
            drafts, model=get_settings().llm_model_chat,
            llm_rerank=True, use_jina_rerank=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Autopilot] AI CPV matching failed: %s", exc)
        return 0
    by_sku = {d.sku: d for d in res.enriched}
    filled = 0
    for idx, it in enumerate(missing):
        draft = by_sku.get(skus[idx])
        if not draft:
            continue
        codes = [official_cpv.resolve_cpv(c)
                 for c in (draft.ai_generated_cpv or [])]
        codes = [c for c in codes if c][:3]
        if codes:
            it["cpv_codes"] = codes
            filled += 1
    if filled:
        logger.info("[Autopilot] AI CPV matching: %d/%d items", filled,
                    len(missing))
    return filled


async def generate_catalog_draft(db: Any, afm: str) -> dict[str, Any]:
    """ΑΦΜ → ΓΕΜΗ (ΚΑΔ!) → LLM → σχέδιο καταλόγου. Fail-safe."""
    from backend.core.investsense import gemi

    company = await gemi.get_company_by_afm(afm)
    if not company:
        return {"available": False, "reason": "Δεν βρέθηκε εταιρεία στο ΓΕΜΗ.",
                "afm": afm}
    # ⚠️ normalize ΟΠΩΣΔΗΠΟΤΕ: το raw χρησιμοποιεί coNameEl/activities —
    # το normalized δίνει name/kad/objective (το bug: έλειπαν ΚΑΔ!)
    company = gemi.normalize_company(company)

    name = str(company.get("name_el") or company.get("name") or "").strip()
    kad = [str(k) for k in (company.get("kad") or []) if k]
    objective = str(company.get("objective") or "")

    hints = await _cpv_hints(db)
    if not hints:
        return {"available": False,
                "reason": "Ο κατάλογος CPV δεν είναι διαθέσιμος ακόμα.",
                "afm": afm}

    from backend.core.investsense.dark_triage import TenderSenseDarkLLM

    llm = TenderSenseDarkLLM()
    try:
        raw = await llm.call(
            system_prompt=_SYSTEM,
            user_prompt=_user_msg(name, kad, objective, hints),
            max_tokens=2500,
            temperature=0.3,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Autopilot] LLM failed: %s", exc)
        return {"available": False, "reason": "Η ανάλυση δεν ολοκληρώθηκε.",
                "afm": afm}

    items = _parse_items(raw)
    if not items:
        return {"available": False,
                "reason": "Δεν προέκυψαν προτάσεις — δοκίμασε ξανά.",
                "afm": afm}
    await _ai_fill_missing_cpvs(items)

    logger.info("[Autopilot] %d drafts για %s (ΚΑΔ: %d)",
                len(items), name[:40], len(kad))
    return {
        "available": True,
        "afm": afm,
        "company": name[:120],
        "kad": kad[:12],
        "objective": objective[:300],
        "items": items,
        "note": ("Σχέδιο από ΓΕΜΗ ΚΑΔ + την αγορά CPV — επεξεργάσου και "
                 "επέλεξε πριν την αποθήκευση! Ο κατάλογος είναι ΔΙΚΟΣ σου!"),
    }
