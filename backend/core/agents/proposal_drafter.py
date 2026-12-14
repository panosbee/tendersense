"""Proposal Drafter agent.

Tender-level proposal synthesizer που:

1. Φέρνει τα προηγούμενα reports (tender_analyzer + price_intelligence) από
   τη βάση.
2. Φέρνει τον κατάλογο προϊόντων του χρήστη.
3. Παραδίδει στο DeepSeek V4-Pro όλο το συνολικό context και του ζητάει να
   παράγει JSON ``ProposalDraftPayload``: cover letter, compliance sheet,
   pricing strategy, gaps, checklist, recommendation.

Διαφορετικό από το παλαιό ``draft_synthesizer.py`` που είναι **per-match**
(ένα προϊόν × ένας διαγωνισμός). Αυτό εδώ είναι **per-tender** συνολικό
προσχέδιο που συνθέτει όλη την ευκαιρία.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import THINKING_ENABLED, estimate_cost_eur, get_llm_client
from backend.db.mongo import get_db
from backend.db.repositories import agent_report_repo
from backend.models.agent_report import (
    AgentReport,
    ProposalDraftPayload,
    TokenUsage,
)
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender


_SYSTEM_PROMPT = """Είσαι senior σύμβουλος δημοσίων προμηθειών στην Ελλάδα,
με 20+ έτη εμπειρία σε προετοιμασία προτάσεων για διαγωνισμούς νοσοκομείων,
δημοτικών συμβάσεων και κρατικών φορέων.

Σου παρέχεται:
1) Τα στοιχεία του διαγωνισμού (φορέας, items, προϋπολογισμός, deadlines)
2) Πλήρης ανάλυση από Tender Analyzer (killer clauses, required docs, items)
3) Price Intelligence με ιστορικά awards και συστάσεις τιμής
4) Κατάλογος προϊόντων του προμηθευτή (αν υπάρχει)

Έργο σου: παράγεις δομημένο JSON προσχέδιο πρότασης (DRAFT — ποτέ τελικό).

ΑΥΣΤΗΡΟΙ ΚΑΝΟΝΕΣ:
1. Απαντάς ΜΟΝΟ έγκυρο JSON object, χωρίς εξηγήσεις πριν/μετά.
2. Όλο το κείμενο στα Ελληνικά, σε επίσημο ύφος δημόσιας προσφοράς.
3. Στο body κάθε section χρησιμοποίησε καθαρό **Markdown** (## για υπο-
   κεφάλαια, λίστες με -, **bold** για σημαντικά).
4. **ΠΟΤΕ μην επινοείς πιστοποιητικά, χαρακτηριστικά ή εμπειρία** που δεν
   αναφέρονται στον κατάλογο.
5. Αν ο διαγωνισμός απαιτεί κάτι που ΔΕΝ έχει ο προμηθευτής → είναι ``gap``
   με κατάλληλο severity.
6. should_participate = false ΜΟΝΟ αν υπάρχουν blocker killer clauses ή
   ολική απουσία matching προϊόντων.
7. Στο pricing section βασίσου στη Price Intelligence — ΜΗΝ προτείνεις τιμή
   αν εκείνη είχε confidence="low".
8. Sections που πρέπει να υπάρχουν (όταν εφαρμόσιμο):
   - cover_letter: Επιστολή υποβολής
   - company_intro: Σύντομη παρουσίαση εταιρείας (placeholder αν χωρίς
     στοιχεία)
   - compliance: Φύλλο συμμόρφωσης ανά απαίτηση της διακήρυξης
   - product_proposal: Τα προτεινόμενα είδη με τεχνικά χαρακτηριστικά
   - pricing: Οικονομική προσφορά (αν υπάρχει επαρκές pricing intel)
   - delivery_terms: Όροι παράδοσης / χρόνοι
   - documents_response: Πώς θα καλυφθούν τα δικαιολογητικά

ΣΧΗΜΑ ΕΞΟΔΟΥ (JSON):
{
  "summary_gr": "string",
  "should_participate": bool,
  "confidence": "high|medium|low",
  "decision_rationale": "string",
  "sections": [{"key":"string","title":"string","body_md":"string"}],
  "suggested_total_price_eur": number|null,
  "suggested_discount_pct": number|null,
  "pricing_strategy": "aggressive|competitive|premium|null",
  "gaps": [{"severity":"blocker|warning|info","description":"string","mitigation":"string|null"}],
  "checklist": [{"label":"string","required":bool,"have_it":bool|null,"notes":"string|null"}],
  "estimated_prep_hours": number|null
}
"""


# ── Context loading ────────────────────────────────────────────────────────
async def _load_user_catalog(user_id: ObjectId | None) -> list[CatalogProduct]:
    if user_id is None:
        return []
    db = get_db()
    cursor = db.catalogs.find({"user_id": user_id, "active": True, "deleted_at": None}).limit(500)
    return [CatalogProduct.model_validate(d) async for d in cursor]


async def _load_prior_reports(
    tender_id: ObjectId, user_id: ObjectId | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Φέρνει τα payloads από analyzer + price intel.  Λείπει = empty dict."""
    analyzer = await agent_report_repo.get_report(
        tender_id, "tender_analyzer", user_id
    )
    if not analyzer:
        # fallback: χωρίς user (global analyzer report)
        analyzer = await agent_report_repo.get_report(
            tender_id, "tender_analyzer", None
        )
    pricing = await agent_report_repo.get_report(
        tender_id, "price_intelligence", user_id
    )
    if not pricing:
        pricing = await agent_report_repo.get_report(
            tender_id, "price_intelligence", None
        )
    return (
        (analyzer or {}).get("payload") or {},
        (pricing or {}).get("payload") or {},
    )


# ── Prompt building ────────────────────────────────────────────────────────
def _format_catalog(products: list[CatalogProduct]) -> str:
    if not products:
        return "[ΧΩΡΙΣ ΚΑΤΑΛΟΓΟ — ο προμηθευτής δεν έχει καταχωρήσει προϊόντα]"
    lines = ["ΚΑΤΑΛΟΓΟΣ ΠΡΟΜΗΘΕΥΤΗ:"]
    for p in products[:200]:  # cap για prompt size
        cat = p.category or "-"
        man = p.manufacturer or "-"
        lines.append(f"- SKU: {p.sku} | {p.name} | cat={cat} | man={man}")
    if len(products) > 200:
        lines.append(f"... (και άλλα {len(products) - 200} προϊόντα)")
    return "\n".join(lines)


def _build_user_prompt(
    tender: Tender,
    analyzer_payload: dict[str, Any],
    pricing_payload: dict[str, Any],
    catalog: list[CatalogProduct],
    rag_context: str = "",
) -> str:
    sections: list[str] = []

    sections.append("=== ΣΤΟΙΧΕΙΑ ΔΙΑΓΩΝΙΣΜΟΥ ===")
    sections.append(f"Φορέας: {tender.authority_name}")
    sections.append(f"Τίτλος: {tender.title}")
    if tender.estimated_value_eur:
        sections.append(f"Προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.deadline:
        sections.append(f"Προθεσμία υποβολής: {tender.deadline.strftime('%d/%m/%Y %H:%M')}")
    if tender.cpv_codes:
        sections.append(f"CPV: {', '.join(tender.cpv_codes)}")
    if tender.url:
        sections.append(f"URL: {tender.url}")

    sections.append("")
    sections.append("=== TENDER ANALYZER REPORT ===")
    if analyzer_payload:
        # Στέλνουμε κρίσιμα μόνο
        compact = {
            "summary": analyzer_payload.get("summary_gr"),
            "required_documents": analyzer_payload.get("required_documents", []),
            "guarantees": analyzer_payload.get("guarantees", []),
            "killer_clauses": analyzer_payload.get("killer_clauses", []),
            "delivery_terms": analyzer_payload.get("delivery_terms"),
            "delivery_location": analyzer_payload.get("delivery_location"),
            "delivery_deadline_days": analyzer_payload.get("delivery_deadline_days"),
            "payment_terms": analyzer_payload.get("payment_terms"),
            "procedure_type": analyzer_payload.get("procedure_type"),
            "award_criterion": analyzer_payload.get("award_criterion"),
            "sample_required": analyzer_payload.get("sample_required"),
            "extracted_items": analyzer_payload.get("extracted_items", []),
            "catalog_matches": analyzer_payload.get("catalog_matches", []),
            "participation_score": analyzer_payload.get("participation_score"),
            "participation_rationale": analyzer_payload.get("participation_rationale"),
        }
        sections.append(json.dumps(compact, ensure_ascii=False, indent=1, default=str))
    else:
        sections.append("(Δεν έχει εκτελεστεί Tender Analyzer agent — βασίσου στα στοιχεία του διαγωνισμού)")

    sections.append("")
    sections.append("=== PRICE INTELLIGENCE REPORT ===")
    if pricing_payload:
        compact = {
            "summary": pricing_payload.get("summary_gr"),
            "estimated_budget_eur": pricing_payload.get("estimated_budget_eur"),
            "suggested_total_bid_eur": pricing_payload.get("suggested_total_bid_eur"),
            "suggested_discount_pct": pricing_payload.get("suggested_discount_pct"),
            "item_recommendations": pricing_payload.get("item_recommendations", []),
            "frequent_winners": pricing_payload.get("frequent_winners", []),
            "authority_history_note": pricing_payload.get("authority_history_note"),
        }
        sections.append(json.dumps(compact, ensure_ascii=False, indent=1, default=str))
    else:
        sections.append("(Δεν έχει εκτελεστεί Price Intelligence agent)")

    sections.append("")
    sections.append("=== ΚΑΤΑΛΟΓΟΣ ΠΡΟΜΗΘΕΥΤΗ ===")
    sections.append(_format_catalog(catalog))

    if rag_context:
        sections.append("")
        sections.append("=== ΑΠΟΣΠΑΣΜΑΤΑ ΤΕΥΧΟΥΣ (RAG — με σελίδες) ===")
        sections.append(
            "Χρησιμοποίησε τα αποσπάσματα για τις απαντήσεις στα δικαιολογητικά/"
            "εγγυήσεις/τεχνικές απαιτήσεις και ανέφερε τη σελίδα όπου έχει νόημα."
        )
        sections.append(rag_context)

    sections.append("")
    sections.append(
        "Παρήγαγε JSON ProposalDraftPayload σύμφωνα με το schema. "
        "Επίστρεψε ΜΟΝΟ JSON object."
    )
    return "\n".join(sections)


def _fingerprint(
    tender: Tender,
    analyzer_payload: dict[str, Any],
    pricing_payload: dict[str, Any],
    catalog: list[CatalogProduct],
) -> str:
    h = hashlib.sha256()
    h.update(tender.source_id.encode())
    h.update(b"|a:")
    h.update((analyzer_payload.get("summary_gr") or "")[:200].encode())
    h.update(b"|p:")
    h.update((pricing_payload.get("summary_gr") or "")[:200].encode())
    h.update(b"|c:")
    for p in catalog:
        h.update(p.sku.encode())
        h.update(b",")
    return h.hexdigest()[:24]


# ── Public entrypoint ──────────────────────────────────────────────────────
async def draft_proposal(
    tender: Tender,
    *,
    user_id: ObjectId | None = None,
    persist: bool = True,
) -> AgentReport:
    """Run Proposal Drafter agent end-to-end (V4-Pro)."""
    settings = get_settings()
    if tender.id is None:
        raise ValueError("Tender must be persisted (have an _id) before drafting.")

    report = AgentReport(
        tender_id=tender.id,
        user_id=user_id,
        kind="proposal_drafter",
        status="pending",
    )
    report.mark_started()

    try:
        analyzer_payload, pricing_payload = await _load_prior_reports(
            tender.id, user_id
        )
        catalog = await _load_user_catalog(user_id)

        if not analyzer_payload and not pricing_payload and not catalog:
            raise ValueError(
                "Cannot draft proposal without context. Run Tender Analyzer "
                "and Price Intelligence first, or provide a catalog."
            )

        report.inputs_fingerprint = _fingerprint(
            tender, analyzer_payload, pricing_payload, catalog
        )

        client = get_llm_client()
        rag_context = ""
        try:
            from backend.core.documents.tender_fulltext import (
                PROPOSAL_RAG_QUERIES,
                rag_sections,
            )

            rag_context = rag_sections(
                str(tender.id), PROPOSAL_RAG_QUERIES, per_query=2, max_total_chars=1800
            )
        except Exception:  # noqa: BLE001
            rag_context = ""
        user_prompt = _build_user_prompt(
            tender, analyzer_payload, pricing_payload, catalog, rag_context
        )

        from backend.core.ai.llm_client import NO_THINKING

        from backend.core.ai.json_utils import loads_lenient

        t0 = time.perf_counter()

        async def _call(extra_instruction: str = "") -> Any:
            messages = [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt + extra_instruction},
            ]
            return await client.chat.completions.create(
                model=settings.llm_model_reasoner,
                messages=messages,
                temperature=0.2,
                max_tokens=int(settings.llm_max_tokens),
                response_format={"type": "json_object"},
                # NO_THINKING: το thinking συγκρούεται με το json_object mode
                # (invalid JSON — το χτύπησε η Nova στο live demo!)!
                extra_body=NO_THINKING,
            )

        resp = await _call()
        raw = resp.choices[0].message.content or "{}"
        parsed: dict | None = None
        try:
            parsed = loads_lenient(raw)
        except ValueError:
            parsed = None
        if parsed is None:
            # RETRY µε αυστηρή οδηγία (production safety!)
            resp = await _call(
                "\n\nΠΡΟΣΟΧΗ: Η απάντηση ΠΡΕΠΕΙ να είναι ΕΝΑ ΕΓΚΥΡΟ JSON object "
                "(response_format=json_object!) χωρίς περιττό κείμενο — και το "
                "summary_gr ΑΥΣΤΗΡΑ 2-4 σύντοµες προτάσεις (όχι κατεβατό!).")
            raw = resp.choices[0].message.content or "{}"
            try:
                parsed = loads_lenient(raw)
            except ValueError as e:
                raise ValueError(
                    f"LLM returned invalid JSON: {e}: {raw[:500]}") from e
        elapsed = time.perf_counter() - t0

        draft = ProposalDraftPayload.model_validate(parsed)
        report.payload = draft.model_dump(mode="json")

        usage = resp.usage
        in_tok = getattr(usage, "prompt_tokens", 0) if usage else 0
        out_tok = getattr(usage, "completion_tokens", 0) if usage else 0
        report.usage = TokenUsage(
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_eur=estimate_cost_eur(settings.llm_model_reasoner, in_tok, out_tok),
            model=settings.llm_model_reasoner,
        )
        report.mark_completed()
        logger.info(
            "Proposal drafter [{}] OK: should_participate={} confidence={} "
            "sections={} gaps={} checklist={} tokens={}/{} cost=€{:.5f} {:.1f}s",
            tender.source_id, draft.should_participate, draft.confidence,
            len(draft.sections), len(draft.gaps), len(draft.checklist),
            in_tok, out_tok, report.usage.cost_eur, elapsed,
        )
    except Exception as e:
        report.mark_failed(str(e))
        logger.exception("Proposal drafter failed for {}: {}", tender.source_id, e)

    if persist:
        await agent_report_repo.ensure_indexes()
        await agent_report_repo.upsert_report(report)

    return report
