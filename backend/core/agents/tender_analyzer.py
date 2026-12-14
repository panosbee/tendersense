"""Tender Analyzer agent.

Given a Tender (with at least one PDF attachment) and optionally a user's
catalog, this agent produces a fully structured :class:`TenderAnalysisPayload`:

- Executive summary in Greek
- Required documents
- Guarantees (participation / performance amounts)
- "Killer clauses" that may disqualify the supplier
- Delivery / payment terms, sample requirements
- Item-by-item extraction from the διακήρυξη body
- Catalog matching (which of the supplier's SKUs can answer which item)
- Participation score (0..1) with rationale

The agent runs entirely against DeepSeek V4 (OpenAI-compatible endpoint) using
``response_format={"type": "json_object"}`` so the output is guaranteed
machine-readable.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

from bson import ObjectId
from loguru import logger
from pydantic import ValidationError

from backend.config import get_settings
from backend.core.ai.llm_client import THINKING_ENABLED, estimate_cost_eur, get_llm_client
from backend.core.documents.pdf_extractor import (
    ExtractedDocument,
    ExtractedPage,
    extract_pdf_text_async,
    fetch_and_extract,
    safe_pdf_cache_path,
)
from backend.db.repositories import agent_report_repo
from backend.models.agent_report import (
    AgentReport,
    TenderAnalysisPayload,
    TokenUsage,
)
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender


# ── Prompt engineering ─────────────────────────────────────────────────────
_SYSTEM_PROMPT = """Είσαι senior αναλυτής δημόσιων διαγωνισμών για την Ελλάδα,
με 20+ έτη εμπειρία σε νοσοκομειακές προμήθειες, δημοτικές συμβάσεις και
κρατικές διακηρύξεις. Διαβάζεις επίσημες ελληνικές διακηρύξεις και βγάζεις
δομημένη ανάλυση JSON για χρήση από Διευθυντή Προμηθειών.

ΑΥΣΤΗΡΟΙ ΚΑΝΟΝΕΣ:
1. Απαντάς ΜΟΝΟ με έγκυρο JSON, χωρίς εξηγήσεις/κείμενο πριν ή μετά.
2. Όλο το ελεύθερο κείμενο γράφεται στα **Ελληνικά**.
3. ΠΟΤΕ μη φαντάζεσαι αριθμούς, ποσά, ημερομηνίες ή όρους που δεν αναφέρονται
   ρητά στο κείμενο της διακήρυξης. Αν δεν υπάρχει η πληροφορία, βάλε null.
4. Killer clauses είναι όροι που ΑΠΟΚΛΕΙΟΥΝ έναν τυπικό μικρομεσαίο
   προμηθευτή (π.χ. ελάχιστος τζίρος >€500k, εμπειρία >3 ετών σε δημόσιο,
   αποκλειστικός αντιπρόσωπος, ISO 13485 για ιατροτεχνολογικά κ.λπ.). Αν
   τέτοιος όρος είναι σαφής, βάλε severity="blocker". Αμφισβητούμενο =
   "warning". Απλή πληροφορία = "info".
5. Το ``participation_score`` πρέπει να είναι αριθμός μεταξύ 0.0 και 1.0
   (ΟΧΙ 0-100). Αντανακλά: σαφήνεια διακήρυξης, λογικότητα προϋπολογισμού,
   εφικτότητα προθεσμιών, απουσία killer clauses, και — όταν δίνεται
   κατάλογος — το ποσοστό ειδών που καλύπτεις. Παράδειγμα: 0.85 = πολύ
   καλή ευκαιρία, 0.30 = πολλά εμπόδια, 0.05 = αδιέξοδο.
6. Αν δοθεί κατάλογος προϊόντων του προμηθευτή, για κάθε item της
   διακήρυξης που αντιστοιχεί σε προϊόν του καταλόγου ΠΡΕΠΕΙ να συμπληρώσεις
   ένα catalog_match (sku, product_name, tender_item_description, confidence
   0..1, rationale).

ΣΧΗΜΑ ΕΞΟΔΟΥ (JSON object με ΑΚΡΙΒΩΣ αυτά τα πεδία):
{
  "summary_gr": "string",
  "required_documents": [{"name":"string","mandatory":bool,"notes":"string|null"}],
  "guarantees": [{"kind":"participation|performance|advance_payment|other",
                  "amount_eur":number|null,"percentage":number|null,
                  "duration_months":int|null,"notes":"string|null"}],
  "killer_clauses": [{"severity":"blocker|warning|info",
                      "description":"string","recommendation":"string|null"}],
  "delivery_terms": "string|null",
  "delivery_location": "string|null",
  "delivery_deadline_days": int|null,
  "payment_terms": "string|null",
  "procedure_type": "string|null",
  "award_criterion": "string|null",
  "sample_required": bool,
  "sample_notes": "string|null",
  "extracted_items": [{"description":"string","quantity":number|null,
                       "unit":"string|null","cpv":"string|null",
                       "estimated_unit_price_eur":number|null,
                       "technical_specs":"string|null"}],
  "catalog_matches": [{"sku":"string","product_name":"string",
                       "tender_item_description":"string",
                       "confidence":number,"rationale":"string|null"}],
  "participation_score": number,
  "participation_rationale": "string|null",
  "win_probability_hint": number|null
}
"""


def _format_catalog(products: list[CatalogProduct]) -> str:
    if not products:
        return "[ΧΩΡΙΣ ΚΑΤΑΛΟΓΟ — δεν δίνεται κατάλογος προμηθευτή για αυτή την ανάλυση]"
    lines = ["ΚΑΤΑΛΟΓΟΣ ΠΡΟΜΗΘΕΥΤΗ (sku | name | category | manufacturer):"]
    for p in products:
        cat = p.category or ""
        man = p.manufacturer or ""
        lines.append(f"- {p.sku} | {p.name} | {cat} | {man}")
    return "\n".join(lines)


def _truncate_pdf_text(doc: ExtractedDocument, max_chars: int = 700_000) -> str:
    """Trim the extracted PDF text to fit comfortably inside V4's 1M context.

    700K chars ≈ 230K tokens for Greek text — the analyzer gets the FULL
    διακήρυξη while leaving room for the system prompt + catalog + a large
    (100k+) output budget. The 1M context makes aggressive slicing obsolete.
    """
    text = doc.text
    if len(text) <= max_chars:
        return text
    head = text[: int(max_chars * 0.7)]
    tail = text[-int(max_chars * 0.3):]
    return f"{head}\n\n[... κείμενο συντομεύτηκε ({len(text) - max_chars} χαρακτήρες παραλείπονται) ...]\n\n{tail}"


def _build_user_prompt(
    tender: Tender,
    pdf_doc: ExtractedDocument,
    catalog: list[CatalogProduct],
    source_note: str = "από PDF",
    rag_context: str = "",
) -> str:
    sections: list[str] = []
    sections.append("=== ΣΤΟΙΧΕΙΑ ΔΙΑΚΗΡΥΞΗΣ (από listing) ===")
    sections.append(f"Φορέας: {tender.authority_name}")
    sections.append(f"Τίτλος: {tender.title}")
    if tender.estimated_value_eur is not None:
        sections.append(f"Εκτιμώμενος προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.cpv_codes:
        sections.append(f"CPV: {', '.join(tender.cpv_codes)}")
    if tender.deadline:
        sections.append(f"Προθεσμία υποβολής: {tender.deadline.strftime('%d/%m/%Y %H:%M')}")
    if tender.url:
        sections.append(f"Σύνδεσμος: {tender.url}")

    sections.append("")
    sections.append(f"=== ΚΕΙΜΕΝΟ ΔΙΑΚΗΡΥΞΗΣ ({source_note}) ===")
    sections.append(_truncate_pdf_text(pdf_doc))

    if rag_context:
        sections.append("")
        sections.append("=== ΣΤΟΧΕΥΜΕΝΑ ΑΠΟΣΠΑΣΜΑΤΑ ΑΠΟ ΤΟ ΠΛΗΡΕΣ ΤΕΥΧΟΣ (RAG — με σελίδες) ===")
        sections.append(
            "Τα αποσπάσματα ανακτήθηκαν με στοχευμένη αναζήτηση από ΟΛΟ το τεύχος. "
            "Χρησιμοποίησέ τα ως ΚΥΡΙΑ πηγή για εγγυήσεις, δικαιολογητικά, τεχνικές "
            "απαιτήσεις, ποινικές ρήτρες και κριτήριο ανάθεσης — και ανέφερε τη σελίδα."
        )
        sections.append(rag_context)

    sections.append("")
    sections.append(_format_catalog(catalog))

    sections.append("")
    sections.append(
        "Παρήγαγε JSON ανάλυση σύμφωνα με το schema του system prompt. "
        "Επίστρεψε ΜΟΝΟ JSON object."
    )
    sections.append(
        "Κράτα την έξοδο παραγωγικά συμπαγή: required_documents έως 18, "
        "killer_clauses έως 10, guarantees έως 6, extracted_items έως 60, "
        "catalog_matches έως 60, και κάθε ελεύθερο κείμενο έως 220 χαρακτήρες. "
        "Αν υπάρχουν περισσότερα, κράτα τα πιο κρίσιμα για απόφαση συμμετοχής."
    )
    return "\n".join(sections)


def _build_compact_retry_prompt(
    tender: Tender,
    pdf_doc: ExtractedDocument,
    catalog: list[CatalogProduct],
    rag_context: str = "",
) -> str:
    sections: list[str] = []
    sections.append("Το προηγούμενο Tender Analyzer output δεν ήταν έγκυρο JSON.")
    sections.append("Κάνε νέα, ΣΥΜΠΑΓΗ ανάλυση και επίστρεψε ΜΟΝΟ valid JSON object.")
    sections.append("Κανόνες συμπίεσης:")
    sections.append("- summary_gr έως 2 προτάσεις.")
    sections.append("- required_documents έως 12, killer_clauses έως 8, guarantees έως 5.")
    sections.append("- extracted_items έως 40. Κάθε description/technical_specs έως 180 χαρακτήρες.")
    sections.append("- catalog_matches έως 40. Μην βάζεις μεγάλα quotes ή markdown.")
    sections.append("- Αν κάτι δεν φαίνεται στο PDF, βάλε null ή κενή λίστα. Μην εφευρίσκεις.")
    sections.append("")
    sections.append("=== ΣΤΟΙΧΕΙΑ ΔΙΑΚΗΡΥΞΗΣ ===")
    sections.append(f"Φορέας: {tender.authority_name}")
    sections.append(f"Τίτλος: {tender.title}")
    if tender.estimated_value_eur is not None:
        sections.append(f"Προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.cpv_codes:
        sections.append(f"CPV: {', '.join(tender.cpv_codes)}")
    if tender.deadline:
        sections.append(f"Προθεσμία: {tender.deadline.strftime('%d/%m/%Y %H:%M')}")
    sections.append("")
    sections.append("=== ΚΕΙΜΕΝΟ PDF ===")
    sections.append(_truncate_pdf_text(pdf_doc, max_chars=110_000))
    if rag_context:
        sections.append("")
        sections.append("=== RAG ΑΠΟΣΠΑΣΜΑΤΑ (σελίδες) ===")
        sections.append(rag_context)
    sections.append("")
    sections.append(_format_catalog(catalog))
    return "\n".join(sections)


def _build_json_repair_prompt(tender: Tender, raw: str) -> str:
    clipped = raw[:32_000]
    if len(raw) > len(clipped):
        clipped += "\n\n[... το draft κόπηκε για επισκευή JSON ...]"

    sections: list[str] = []
    sections.append("Το παρακάτω Tender Analyzer draft δεν είναι έγκυρο JSON ή κόπηκε στη μέση.")
    sections.append("Επισκεύασέ το σε ΕΓΚΥΡΟ JSON object με ΑΚΡΙΒΩΣ τα πεδία του system schema.")
    sections.append("Κανόνες:")
    sections.append("- Μην προσθέτεις πληροφορίες που δεν υπάρχουν στο draft ή στο listing.")
    sections.append("- Αν ένα πεδίο δεν φαίνεται καθαρά, βάλε null, false ή [] ανάλογα με το schema.")
    sections.append("- Κράτα summary_gr έως 2 προτάσεις, λίστες σύντομες και strings κάτω από 180 χαρακτήρες.")
    sections.append("- Επίστρεψε ΜΟΝΟ JSON object, χωρίς markdown.")
    sections.append("")
    sections.append("=== LISTING ===")
    sections.append(f"Φορέας: {tender.authority_name}")
    sections.append(f"Τίτλος: {tender.title}")
    if tender.estimated_value_eur is not None:
        sections.append(f"Προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.cpv_codes:
        sections.append(f"CPV: {', '.join(tender.cpv_codes)}")
    if tender.deadline:
        sections.append(f"Προθεσμία: {tender.deadline.strftime('%d/%m/%Y %H:%M')}")
    sections.append("")
    sections.append("=== BROKEN JSON DRAFT ===")
    sections.append(clipped)
    return "\n".join(sections)


def _safe_parse_json(content: str) -> dict[str, Any]:
    from backend.core.ai.json_utils import loads_lenient

    return loads_lenient(content)


def _usage_from_response(response: Any, model_name: str) -> TokenUsage:
    usage = response.usage
    in_tok = getattr(usage, "prompt_tokens", 0) if usage else 0
    out_tok = getattr(usage, "completion_tokens", 0) if usage else 0
    return TokenUsage(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_eur=estimate_cost_eur(model_name, in_tok, out_tok),
        model=model_name,
    )


def _combine_usage(primary: TokenUsage, retry: TokenUsage) -> TokenUsage:
    model_name = primary.model or retry.model
    return TokenUsage(
        input_tokens=primary.input_tokens + retry.input_tokens,
        output_tokens=primary.output_tokens + retry.output_tokens,
        cost_eur=round(primary.cost_eur + retry.cost_eur, 6),
        model=model_name,
    )


def _fingerprint(
    tender: Tender, pdf_doc: ExtractedDocument, catalog: list[CatalogProduct]
) -> str:
    h = hashlib.sha256()
    h.update(tender.source_id.encode())
    h.update(b"|")
    h.update(str(pdf_doc.char_count).encode())
    h.update(b"|")
    for p in catalog:
        h.update(p.sku.encode())
        h.update(b",")
    return h.hexdigest()[:24]


def _metadata_fingerprint(tender: Tender, reason: str | None) -> str:
    h = hashlib.sha256()
    h.update(tender.source_id.encode())
    h.update((tender.title or "").encode())
    h.update((tender.description or "").encode())
    h.update((tender.enriched_text or "").encode())
    h.update(json.dumps(tender.extra_metadata or {}, ensure_ascii=False, sort_keys=True, default=str).encode())
    h.update((reason or "").encode())
    return h.hexdigest()[:24]


def _source_text(tender: Tender, max_chars: int = 12_000) -> str:
    parts = [tender.title or "", tender.description or "", tender.enriched_text or ""]
    if tender.extra_metadata:
        parts.append(json.dumps(tender.extra_metadata, ensure_ascii=False, default=str))
    text = "\n".join(part.strip() for part in parts if part and part.strip())
    return text[:max_chars]


def _contains_any(text: str, *needles: str) -> bool:
    folded = text.casefold()
    return any(needle.casefold() in folded for needle in needles)


def _metadata_required_documents(text: str) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    candidates = [
        ("Οικονομική προσφορά", ("οικονομική προσφορά", "οικονομικη προσφορα")),
        ("Υπεύθυνη δήλωση", ("υπεύθυνη δήλωση", "υπευθυνη δηλωση")),
        ("Πιστοποιητικό ISO", ("iso 9001", "iso 13485", "πιστοποιητικό iso")),
        ("Πιστοποιητικό CE", (" ce ", "πιστοποιητικό ce", "σήμανση ce")),
        ("Ποινικό μητρώο", ("ποινικού μητρώου", "ποινικο μητρωο")),
        ("Φορολογική ενημερότητα", ("φορολογική ενημερότητα", "φορολογικη ενημεροτητα")),
        ("Ασφαλιστική ενημερότητα", ("ασφαλιστική ενημερότητα", "ασφαλιστικη ενημεροτητα")),
    ]
    for name, needles in candidates:
        if _contains_any(text, *needles):
            docs.append({
                "name": name,
                "mandatory": True,
                "notes": "Ανιχνεύθηκε στο διαθέσιμο source text/listing.",
            })
    return docs


def _metadata_items(tender: Tender) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for item in tender.items or []:
        items.append({
            "description": item.description[:220],
            "quantity": item.quantity,
            "unit": item.unit,
            "cpv": (item.cpv_codes or tender.cpv_codes or [None])[0],
            "estimated_unit_price_eur": None,
            "technical_specs": None,
        })
    if items:
        return items[:60]
    description = (tender.description or tender.title or "").strip()
    if description:
        items.append({
            "description": description[:220],
            "quantity": None,
            "unit": None,
            "cpv": (tender.cpv_codes or [None])[0],
            "estimated_unit_price_eur": None,
            "technical_specs": (tender.enriched_text or "")[:220] or None,
        })
    return items


def _metadata_procedure(text: str, title: str) -> str | None:
    source = f"{title}\n{text}".casefold()
    if "ανοικτ" in source:
        return "ανοικτός διαγωνισμός"
    if "έρευνα αγοράς" in source or "ερευνα αγορας" in source:
        return "έρευνα αγοράς"
    if "πρόσκληση" in source or "προσκληση" in source:
        return "πρόσκληση υποβολής προσφοράς"
    return None


def _metadata_award_criterion(text: str) -> str | None:
    if _contains_any(text, "χαμηλότερη τιμή", "χαμηλοτερη τιμη"):
        return "χαμηλότερη τιμή"
    if _contains_any(text, "πλέον συμφέρουσα", "πλεον συμφερουσα"):
        return "πλέον συμφέρουσα προσφορά"
    return None


def _metadata_participation_score(tender: Tender, text: str) -> tuple[float, str]:
    from datetime import timezone as _timezone

    from backend.models.base import utcnow as _utcnow

    score = 0.42
    reasons = [
        "Σύντομη source-grounded ανάλυση από listing/metadata επειδή το πλήρες PDF analysis δεν ολοκληρώθηκε εντός χρόνου."
    ]
    if tender.deadline:
        deadline = tender.deadline if tender.deadline.tzinfo else tender.deadline.replace(tzinfo=_timezone.utc)
        if deadline < _utcnow():
            score = min(score, 0.08)
            reasons.append("Η προθεσμία φαίνεται να έχει περάσει.")
    if _contains_any(text, "προσκεκλημένοι", "προσκεκλημενοι", "μόνο συγκεκριμένοι", "μονο συγκεκριμενοι"):
        score = min(score, 0.28)
        reasons.append("Το διαθέσιμο κείμενο δείχνει περιορισμένη πρόσκληση/συγκεκριμένους φορείς.")
    if tender.estimated_value_eur and tender.estimated_value_eur > 0:
        reasons.append(f"Υπάρχει καταγεγραμμένος προϋπολογισμός {tender.estimated_value_eur:,.2f} €.")
    if tender.cpv_codes:
        reasons.append(f"Υπάρχουν CPV: {', '.join(tender.cpv_codes[:6])}.")
    return max(0.0, min(1.0, round(score, 3))), " ".join(reasons)


async def build_lightweight_tender_analysis(
    tender: Tender,
    *,
    user_id: ObjectId | None = None,
    persist: bool = True,
    reason: str | None = None,
) -> AgentReport:
    if tender.id is None:
        raise ValueError("Tender must be persisted (have an _id) before analysis.")

    report = AgentReport(
        tender_id=tender.id,
        user_id=user_id,
        kind="tender_analyzer",
        status="pending",
    )
    report.mark_started()
    text = _source_text(tender)
    score, rationale = _metadata_participation_score(tender, text)
    summary_parts = [tender.title]
    if tender.authority_name:
        summary_parts.append(f"Φορέας: {tender.authority_name}")
    if tender.estimated_value_eur is not None:
        summary_parts.append(f"Προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.cpv_codes:
        summary_parts.append(f"CPV: {', '.join(tender.cpv_codes[:6])}")
    summary = ". ".join(part for part in summary_parts if part)[:700]
    if reason:
        summary += f". Σημείωση: χρησιμοποιήθηκε σύντομη source-grounded ανάλυση λόγω: {reason[:180]}."

    sample_required = _contains_any(text, "δείγμα", "δειγμα", "sample")
    payload = TenderAnalysisPayload(
        summary_gr=summary,
        required_documents=_metadata_required_documents(text),
        guarantees=[],
        killer_clauses=[],
        delivery_terms=None,
        delivery_location=None,
        delivery_deadline_days=None,
        payment_terms=None,
        procedure_type=_metadata_procedure(text, tender.title or ""),
        award_criterion=_metadata_award_criterion(text),
        sample_required=sample_required,
        sample_notes="Ανιχνεύθηκε αναφορά σε δείγμα στο διαθέσιμο source text." if sample_required else None,
        extracted_items=_metadata_items(tender),
        catalog_matches=[],
        participation_score=score,
        participation_rationale=rationale,
        win_probability_hint=None,
    )
    report.payload = payload.model_dump(mode="json")
    report.inputs_fingerprint = _metadata_fingerprint(tender, reason)
    report.usage = TokenUsage(model="deterministic_source_metadata_tender_analyzer")
    report.mark_completed()
    logger.warning(
        "Tender analyzer [{}] using lightweight source metadata report: {}",
        tender.source_id,
        reason or "full analysis unavailable",
    )

    if persist:
        await agent_report_repo.ensure_indexes()
        await agent_report_repo.upsert_report(report)
    return report


# ── PDF resolution ─────────────────────────────────────────────────────────
_MIN_SOURCE_TEXT_CHARS = 400
_MAX_SOURCE_TEXT_CHARS = 120_000


def _text_document(text: str) -> ExtractedDocument:
    """Τυλίγει ελεύθερο κείμενο σε ExtractedDocument (όπως ένα μονοσέλιδο PDF)."""
    doc = ExtractedDocument(source_path=Path("<source-text>"))
    doc.total_pages = 1
    doc.pages = [ExtractedPage(page_number=1, text=text, used_ocr=False)]
    return doc


async def _resolve_document(tender: Tender) -> tuple[ExtractedDocument, str]:
    """Βρίσκει το καλύτερο διαθέσιμο κείμενο διακήρυξης.

    Ιεραρχία:
    1. ΕΠΙΣΗΜΟ PDF διακήρυξης από το ΚΗΜΔΗΣ Open Data (notice attachment)
       — το πλήρες κείμενο που δημοσίευσε η αναθέτουσα (και για ΕΣΗΔΗΣ).
    2. PDF attachment (τοπικά ή download)
    3. Δημόσιο κείμενο από το detail page (description/enriched_text)
    4. Jina Reader στο tender.url (για portals που μπλοκάρουν τα PDF αλλά
       αφήνουν ανοιχτή τη σελίδα — π.χ. iSupplies)
    5. Αποτυχία → ο caller πέφτει σε lightweight.
    """
    notice_doc = await _resolve_notice_attachment(tender)
    if notice_doc:
        return notice_doc, "από το επίσημο PDF της διακήρυξης (ΚΗΜΔΗΣ)"

    try:
        return await _resolve_pdf(tender), "από PDF"
    except ValueError as pdf_err:
        logger.info(
            "Analyzer: PDF unavailable for {} — δοκιμή δημόσιου κειμένου: {}",
            tender.source_id, pdf_err,
        )

    text = " ".join(
        part for part in ((tender.description or ""), (tender.enriched_text or "")) if part
    ).strip()
    if len(text) >= _MIN_SOURCE_TEXT_CHARS:
        return _text_document(text[:_MAX_SOURCE_TEXT_CHARS]), "από τη δημόσια σελίδα του διαγωνισμού"

    if tender.url:
        try:
            from backend.core.web.local_fetch import fetch_web_text_async

            content = await fetch_web_text_async(tender.url)
            if len(content) >= _MIN_SOURCE_TEXT_CHARS:
                return _text_document(content[:_MAX_SOURCE_TEXT_CHARS]), (
                    "από τη δημόσια σελίδα του διαγωνισμού"
                )
            logger.info(
                "Analyzer: local fetch returned only {} chars for {}",
                len(content), tender.source_id,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Analyzer: local fetch failed for {}: {}", tender.source_id, exc)

    raise ValueError(
        "Δεν ήταν δυνατή η λήψη της διακήρυξης για τον διαγωνισμό "
        f"{tender.source_id}: το PDF δεν είναι δημόσια διαθέσιμο και η "
        "δημόσια σελίδα δεν περιέχει αρκετό κείμενο."
    )
async def _resolve_notice_attachment(tender: Tender) -> ExtractedDocument | None:
    """Το επίσημο PDF της διακήρυξης από το ΚΗΜΔΗΣ Open Data API.

    GET /khmdhs-opendata/notice/attachment/{ΑΔΑΜ} — δουλεύει για ΚΑΘΕ
    δημοσιευμένη διακήρυξη (και για τις ΕΣΗΔΗΣ), χωρίς login, χωρίς
    scraping. Βρίσκει τον ΑΔΑΜ από: extra_metadata.kimdis_adam /
    source_id (##PROC#########) / dedup_keys.
    """
    adam: str | None = None
    em = tender.extra_metadata or {}
    adam = em.get("kimdis_adam") or em.get("notice_adam") or em.get("adam")
    sid = tender.source_id or ""
    if not adam and re.fullmatch(r"\d{2}PROC\d{9}", sid):
        adam = sid
    if not adam:
        for key in (tender.dedup_keys if hasattr(tender, "dedup_keys") else []) or []:
            if re.fullmatch(r"\d{2}PROC\d{9}", key):
                adam = key
                break
    if not adam:
        return None

    settings = get_settings()
    pdf_dir = settings.tender_pdf_dir / "kimdis_notice"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    target = safe_pdf_cache_path(pdf_dir, adam, f"{adam}.pdf")
    if target.exists():
        try:
            return await extract_pdf_text_async(target)
        except Exception as exc:
            logger.warning(
                "Analyzer: cached notice PDF {} unreadable ({}) — θα ξαναγίνει download",
                target.name, exc,
            )
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
    url = f"https://cerpp.eprocurement.gov.gr/khmdhs-opendata/notice/attachment/{adam}"
    try:
        return await fetch_and_extract(url, target)
    except Exception as exc:  # noqa: BLE001
        logger.info(
            "Analyzer: notice attachment unavailable for {} ({}): {}",
            adam, tender.source_id, exc,
        )
        return None


async def _resolve_pdf(tender: Tender) -> ExtractedDocument:
    """Locate (or download) the διακήρυξη PDF and extract its text."""
    settings = get_settings()
    pdf_dir = settings.tender_pdf_dir / (tender.source or "unknown")
    pdf_dir.mkdir(parents=True, exist_ok=True)

    # Prefer locally cached attachment if present — αν είναι κατεστραμμένο
    # (μερικό download / HTML που σώθηκε ως .pdf), σβήσ' το και ξανακατέβασε.
    for att in tender.attachments:
        if att.local_path:
            local = Path(att.local_path)
            if local.exists():
                try:
                    return await extract_pdf_text_async(local)
                except Exception as exc:
                    logger.warning(
                        "Analyzer: cached PDF {} unreadable ({}) — θα ξαναγίνει download",
                        local.name, exc,
                    )
                    try:
                        local.unlink(missing_ok=True)
                    except OSError:
                        pass

    # Otherwise: download the first attachment, or fallback to tender.url
    candidates: list[tuple[str, Path]] = []
    for att in tender.attachments:
        if att.url:
            target = safe_pdf_cache_path(pdf_dir, tender.source_id, att.filename or "attachment.pdf")
            candidates.append((att.url, target))
    if not candidates and tender.url:
        target = safe_pdf_cache_path(pdf_dir, tender.source_id)
        candidates.append((tender.url, target))

    if not candidates:
        raise ValueError(
            f"Tender {tender.source}/{tender.source_id} has no PDF attachment "
            "and no URL — cannot run analyzer."
        )

    errors: list[str] = []
    for url, target in candidates:
        try:
            return await fetch_and_extract(url, target)
        except Exception as e:
            errors.append(f"{url}: {e}")
            logger.warning(
                "Analyzer: PDF fetch failed for {} ({}): {}", tender.source_id, url, e
            )
    raise ValueError(
        "Δεν ήταν δυνατή η λήψη της διακήρυξης ως PDF για τον διαγωνισμό "
        f"{tender.source_id}. Πιθανές αιτίες: το PDF απαιτεί σύνδεση στο portal, "
        "ή το αρχείο δεν είναι δημόσια διαθέσιμο. ("
        + " | ".join(errors[:2])
        + ")"
    )


# ── Public entrypoint ──────────────────────────────────────────────────────
async def analyze_tender(
    tender: Tender,
    *,
    catalog: list[CatalogProduct] | None = None,
    user_id: ObjectId | None = None,
    persist: bool = True,
) -> AgentReport:
    """Run the Tender Analyzer agent end-to-end.

    Args:
        tender: The tender to analyze.  Must have at least one PDF attachment
            or a URL pointing to a PDF.
        catalog: Optional list of supplier catalog products.  When supplied
            the agent fills ``catalog_matches``.
        user_id: Persisted on the report so it can be retrieved per-user.
        persist: When True (default) the resulting :class:`AgentReport` is
            upserted into the ``agent_reports`` collection.

    Always uses DeepSeek V4-Pro (top reasoning, 1M context) — η ποιότητα
    συλλογισμού είναι κρίσιμη για killer-clause detection και scoring.
    """
    settings = get_settings()
    catalog = catalog or []
    model_name = settings.llm_model_reasoner  # always V4-Pro

    if tender.id is None:
        raise ValueError("Tender must be persisted (have an _id) before analysis.")

    report = AgentReport(
        tender_id=tender.id,
        user_id=user_id,
        kind="tender_analyzer",
        status="pending",
    )
    report.mark_started()

    try:
        pdf_doc, source_note = await _resolve_document(tender)
        report.pdf_pages = pdf_doc.total_pages
        report.pdf_chars = pdf_doc.char_count
        report.pdf_used_ocr_pages = pdf_doc.ocr_pages
        report.inputs_fingerprint = _fingerprint(tender, pdf_doc, catalog)

        # Πλήρες κείμενο → Mongo + page-aware RAG chunks (OCR-aware).
        # Best effort: το RAG δεν πρέπει ΠΟΤΕ να μπλοκάρει την ανάλυση.
        rag_context = ""
        try:
            from backend.core.documents.tender_fulltext import (
                rag_sections,
                store_tender_document,
            )

            page_texts = [
                {"page": p.page_number, "text": p.text, "ocr": p.used_ocr}
                for p in pdf_doc.pages
            ]
            source_file = (
                pdf_doc.source_path.name if getattr(pdf_doc, "source_path", None) else source_note
            )
            await store_tender_document(
                tender=tender,
                page_texts=page_texts,
                source_file=source_file[:160],
                method="pdf_ocr" if pdf_doc.ocr_pages else "pdf_text",
            )
            rag_context = rag_sections(str(tender.id))
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Tender analyzer [{}]: fulltext/RAG indexing failed: {}",
                tender.source_id, exc,
            )

        client = get_llm_client()
        user_prompt = _build_user_prompt(tender, pdf_doc, catalog, source_note, rag_context)

        t0 = time.perf_counter()
        resp = await client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=int(settings.llm_max_output_tokens),
            response_format={"type": "json_object"},
            extra_body=THINKING_ENABLED,
        )
        elapsed = time.perf_counter() - t0
        raw = resp.choices[0].message.content or "{}"
        report.usage = _usage_from_response(resp, model_name)

        try:
            parsed = _safe_parse_json(raw)
            analysis = TenderAnalysisPayload.model_validate(parsed)
        except (json.JSONDecodeError, ValidationError, ValueError) as first_error:
            finish_reason = getattr(resp.choices[0], "finish_reason", None)
            logger.warning(
                "Tender analyzer [{}] JSON failed finish_reason={} error={} preview={!r}; retrying compact",
                tender.source_id,
                finish_reason,
                first_error,
                raw[:700],
            )
            repair_t0 = time.perf_counter()
            repair_resp = await client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": _build_json_repair_prompt(tender, raw)},
                ],
                temperature=0.0,
                max_tokens=3500,
                response_format={"type": "json_object"},
                extra_body=NO_THINKING,
            )
            elapsed += time.perf_counter() - repair_t0
            repair_raw = repair_resp.choices[0].message.content or "{}"
            report.usage = _combine_usage(report.usage, _usage_from_response(repair_resp, model_name))
            retry_t0 = time.perf_counter()
            try:
                parsed = _safe_parse_json(repair_raw)
                analysis = TenderAnalysisPayload.model_validate(parsed)
                logger.info("Tender analyzer [{}] JSON repaired from draft", tender.source_id)
            except (json.JSONDecodeError, ValidationError, ValueError) as repair_error:
                logger.warning(
                    "Tender analyzer [{}] JSON repair failed error={} preview={!r}; retrying compact PDF pass",
                    tender.source_id,
                    repair_error,
                    repair_raw[:700],
                )
                retry_resp = await client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {"role": "user", "content": _build_compact_retry_prompt(tender, pdf_doc, catalog, rag_context)},
                    ],
                    temperature=0.0,
                    max_tokens=4000,
                    response_format={"type": "json_object"},
                    extra_body=NO_THINKING,
                )
                elapsed += time.perf_counter() - retry_t0
                retry_raw = retry_resp.choices[0].message.content or "{}"
                report.usage = _combine_usage(report.usage, _usage_from_response(retry_resp, model_name))
                try:
                    parsed = _safe_parse_json(retry_raw)
                    analysis = TenderAnalysisPayload.model_validate(parsed)
                except (json.JSONDecodeError, ValidationError, ValueError) as retry_error:
                    raise ValueError(
                        f"LLM returned invalid JSON after repair and compact retry: {retry_error}: {retry_raw[:700]}"
                    ) from retry_error

        # Validate against the typed schema (drops unknown fields, fills defaults)
        report.payload = analysis.model_dump()
        report.mark_completed()
        logger.info(
            "Tender analyzer [{}] OK: {} pages, {} chars, score={:.2f}, "
            "tokens={}/{}, cost=€{:.5f}, {:.1f}s",
            tender.source_id, pdf_doc.total_pages, pdf_doc.char_count,
            analysis.participation_score, report.usage.input_tokens, report.usage.output_tokens,
            report.usage.cost_eur, elapsed,
        )
    except Exception as e:
        # Αν η διακήρυξη δεν είναι διαθέσιμη ως PDF (login-gated, missing,
        # corrupted), πέσε σε deterministic lightweight ανάλυση αντί για failed
        # report — ο χρήστης παίρνει χρήσιμη σύνοψη και καθαρό μήνυμα.
        if isinstance(e, (FileNotFoundError, ValueError)):
            try:
                return await build_lightweight_tender_analysis(
                    tender,
                    user_id=user_id,
                    persist=persist,
                    reason=str(e)[:200],
                )
            except Exception as fallback_exc:  # noqa: BLE001
                logger.warning("lightweight fallback also failed: {}", fallback_exc)
        report.mark_failed(str(e))
        logger.exception("Tender analyzer failed for {}: {}", tender.source_id, e)

    if persist:
        await agent_report_repo.ensure_indexes()
        await agent_report_repo.upsert_report(report)

    return report
