"""Proposal draft synthesizer (Layer 5 §6 — Draft offer synthesis).

Given a (tender × catalog product) pair, calls the DeepSeek **reasoner** model
to produce a structured Greek proposal draft:

- Executive summary
- Compliance sheet (φύλλο συμμόρφωσης) — point-by-point against tender requirements
- Pricing rationale + suggested price
- Submission checklist (δικαιολογητικά)

Hard rules baked into the prompt:
- Greek output only (the doc is for Greek public-sector submission).
- "DRAFT — Human approval required" disclaimer at the top of every section.
- NEVER fabricate certifications / specs the product doesn't claim.
- If the tender requires something the product doesn't have → flag it as a gap.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.core.ai.llm_client import THINKING_ENABLED, estimate_cost_eur, get_llm_client
from backend.core.diavgeia.client import aggregate_pricing, search_awards
from backend.models.catalog import CatalogProduct
from backend.models.draft import ChecklistItem, DraftSection, PriceSuggestion
from backend.models.match import Match, ScoreBreakdown
from backend.models.tender import Tender


# ── Strict response schema for the LLM ──────────────────────────────────────
class _DraftSectionLLM(BaseModel):
    key: str = Field(description="Stable id, e.g. 'compliance', 'cover_letter'")
    title: str = Field(description="Greek title shown to user")
    content: str = Field(description="Greek Markdown body")


class _PriceLLM(BaseModel):
    suggested_price_eur: float
    rationale: str


class _ChecklistLLM(BaseModel):
    label: str
    required: bool = True


class _DraftLLMResponse(BaseModel):
    summary: str = Field(description="2-4 πρόταση εκτίμηση της ευκαιρίας")
    sections: list[_DraftSectionLLM]
    price: _PriceLLM | None = None
    checklist: list[_ChecklistLLM] = Field(default_factory=list)
    gaps: list[str] = Field(
        default_factory=list,
        description="Ελλείψεις του προϊόντος έναντι των απαιτήσεων του διαγωνισμού.",
    )


@dataclass(slots=True)
class SynthesisResult:
    summary: str
    sections: list[DraftSection]
    price: PriceSuggestion | None
    checklist: list[ChecklistItem]
    gaps: list[str]
    model: str
    input_tokens: int
    output_tokens: int
    cost_eur: float


_SYSTEM_PROMPT = """\
Είσαι senior προετοιμαστής προσφορών δημοσίων διαγωνισμών στην Ελλάδα.
Παράγεις ΣΧΕΔΙΟ προσφοράς (DRAFT) — ποτέ τελική προσφορά. Ο χρήστης ΘΑ το ελέγξει.

ΑΠΑΡΑΒΑΤΟΙ ΚΑΝΟΝΕΣ:
1. Γράφεις ΑΠΟΚΛΕΙΣΤΙΚΑ στα Ελληνικά (η προσφορά κατατίθεται σε ελληνικό φορέα).
2. ΠΟΤΕ μην επινοείς τεχνικά χαρακτηριστικά, πιστοποιητικά (CE/ISO κλπ.) ή τιμές που δεν δίνονται ρητά.
3. Αν ο διαγωνισμός ζητάει κάτι που το προϊόν δεν αναφέρει → καταγράφεις την έλλειψη στο πεδίο "gaps".
4. Στο φύλλο συμμόρφωσης αναφέρεις σημείο-προς-σημείο τις απαιτήσεις του διαγωνισμού και απαντάς "ΣΥΜΜΟΡΦΩΝΕΤΑΙ"/"ΔΕΝ ΣΥΜΜΟΡΦΩΝΕΤΑΙ"/"ΑΠΑΙΤΕΙ ΕΠΙΒΕΒΑΙΩΣΗ" + σύντομο σχόλιο.
5. Η τιμή προτείνεται με βάση: floor_price (αν δίνεται), εκτιμώμενο προϋπολογισμό, αναμενόμενο ανταγωνισμό. Δικαιολόγησε.
6. Επιστρέφεις ΜΟΝΟ valid JSON σύμφωνα με το schema. Καμία επεξήγηση εκτός JSON.

Χρησιμοποίησε τα εξής sections (keys):
- "cover_letter": Συνοδευτική επιστολή
- "compliance": Φύλλο συμμόρφωσης
- "technical_offer": Τεχνική προσφορά
- "commercial_offer": Οικονομική προσφορά (ονομαστική τιμή + αιτιολόγηση)
- "delivery_warranty": Παράδοση & εγγύηση

Στο checklist βάλε τα δικαιολογητικά που ζητάει ο διαγωνισμός (π.χ. ΕΕΕΣ, φορολογική ενημερότητα, CE certificate κλπ.) — αν δεν αναφέρονται ρητά, βάλε τα συνήθη minimum.
"""


def _build_user_prompt(
    *,
    tender: Tender,
    product: CatalogProduct,
    breakdown: ScoreBreakdown,
    summary_text: str | None,
) -> str:
    parts: list[str] = []
    parts.append("=== ΔΙΑΓΩΝΙΣΜΟΣ ===")
    parts.append(f"Φορέας: {tender.authority_name}")
    parts.append(f"Τίτλος: {tender.title}")
    if tender.estimated_value_eur is not None:
        parts.append(f"Προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.deadline:
        parts.append(f"Λήξη υποβολής: {tender.deadline.strftime('%d/%m/%Y %H:%M')}")
    if tender.cpv_codes:
        parts.append(f"CPV: {', '.join(tender.cpv_codes)}")
    extra = tender.extra_metadata or {}
    for label, key in (
        ("Κριτήριο ανάθεσης", "award_criterion"),
        ("Τόπος", "location"),
        ("Κατηγορία", "supply_category"),
    ):
        if v := extra.get(key):
            parts.append(f"{label}: {v}")
    if tender.description and tender.description != tender.title:
        parts.append(f"\nΠεριγραφή / Απαιτήσεις:\n{tender.description}")
    if tender.items:
        parts.append("\nΕίδη:")
        for it in tender.items:
            qty = f" ({it.quantity} {it.unit})" if it.quantity else ""
            parts.append(f"- {it.description}{qty}")
    if summary_text:
        parts.append(f"\nΠΡΟΗΓΟΥΜΕΝΗ ΑΝΑΛΥΣΗ:\n{summary_text}")

    parts.append("\n=== ΠΡΟΪΟΝ ΥΠΟΨΗΦΙΟΥ ===")
    parts.append(f"SKU: {product.sku}")
    parts.append(f"Όνομα: {product.name}")
    if product.manufacturer:
        parts.append(f"Κατασκευαστής: {product.manufacturer}")
    if product.category:
        parts.append(f"Κατηγορία: {product.category}")
    if product.description:
        parts.append(f"Περιγραφή: {product.description}")
    if product.technical_specs:
        parts.append(f"Τεχνικά χαρακτηριστικά:\n{product.technical_specs}")
    if product.effective_synonyms:
        parts.append(f"Συναφείς όροι: {', '.join(product.effective_synonyms)}")
    if product.ai_generated_cpv:
        parts.append(f"CPV προϊόντος: {', '.join(product.ai_generated_cpv)}")

    pricing = product.pricing
    parts.append("\n=== ΟΙΚΟΝΟΜΙΚΑ ===")
    parts.append(f"Τιμή τιμοκαταλόγου: {_money(pricing.list_price)}")
    parts.append(f"Floor price (απαγορευμένο να πέσεις κάτω): {_money(pricing.floor_price)}")
    parts.append(f"Στόχος τιμής: {_money(pricing.target_price)}")
    parts.append(f"Τελευταία νικητήρια: {_money(pricing.last_won_price)}")

    parts.append("\n=== MATCH SCORING ===")
    parts.append(f"Final score: {breakdown.final:.2f}")
    parts.append(
        f"CPV={breakdown.cpv:.2f} keyword={breakdown.keyword:.2f} semantic={breakdown.semantic:.2f}"
    )
    if breakdown.matched_keywords:
        parts.append(f"Όροι που ταίριαξαν: {', '.join(breakdown.matched_keywords)}")

    parts.append(
        "\nΠαρήγαγε JSON draft σύμφωνα με το schema του system prompt. "
        "Όλα τα κείμενα στα Ελληνικά. Σήμανσε ξεκάθαρα τυχόν ελλείψεις στα 'gaps'."
    )
    return "\n".join(parts)


def _money(v: float | None) -> str:
    return f"{v:,.2f} €" if v is not None else "—"


async def _fetch_pricing_context(
    tender: Tender, product: CatalogProduct, *, max_items: int = 5
) -> str | None:
    """Pull recent Διαύγεια awards for similar items to anchor the price.

    Best-effort: if Diavgeia is down or returns nothing useful, we skip the
    section entirely (no fabricated pricing).
    """
    query_terms: list[str] = []
    if product.name:
        query_terms.append(product.name)
    if product.category and product.category not in (product.name or ""):
        query_terms.append(product.category)
    if not query_terms:
        return None
    query = " ".join(query_terms)[:120]

    try:
        result = await search_awards(query, page=0, size=max_items, award_only=True)
    except Exception as e:
        logger.warning("draft synth: diavgeia lookup failed: {}", e)
        return None

    decisions = [d for d in result.get("decisions", []) if d.get("amount_eur")]
    if not decisions:
        return None

    pricing = aggregate_pricing(decisions)
    lines = [
        "Ιστορικές κατακυρώσεις Διαύγειας (best-effort, για αναφορά):",
        f"- Στατιστικά: count={pricing['with_amount']} min={_money(pricing['min'])} "
        f"median={_money(pricing['median'])} max={_money(pricing['max'])} avg={_money(pricing['avg'])}",
    ]
    for d in decisions[:max_items]:
        date = d.get("issue_date").strftime("%d/%m/%Y") if d.get("issue_date") else "—"
        org = (d.get("organization_label") or "—")[:80]
        contractor = d.get("contractor_name") or "—"
        subject = (d.get("subject") or "")[:120]
        lines.append(
            f"- {date} | {org} | {_money(d.get('amount_eur'))} | "
            f"ανάδοχος: {contractor} | {subject}"
        )
    return "\n".join(lines)


async def synthesize_draft(
    *,
    match: Match,
    tender: Tender,
    product: CatalogProduct,
    summary_text: str | None = None,
) -> SynthesisResult:
    s = get_settings()
    client = get_llm_client()

    schema_hint = _DraftLLMResponse.model_json_schema()
    pricing_context = await _fetch_pricing_context(tender, product)
    user_prompt = _build_user_prompt(
        tender=tender,
        product=product,
        breakdown=match.score_breakdown,
        summary_text=summary_text,
    )
    if pricing_context:
        user_prompt += "\n\n=== ΙΣΤΟΡΙΚΕΣ ΚΑΤΑΚΥΡΩΣΕΙΣ (ΔΙΑΥΓΕΙΑ) ===\n" + pricing_context
    user_prompt += "\n\nJSON SCHEMA:\n" + json.dumps(schema_hint, ensure_ascii=False)

    resp = await client.chat.completions.create(
        model=s.llm_model_reasoner,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
        temperature=0.4,
        max_tokens=int(s.llm_max_tokens),
        extra_body=THINKING_ENABLED,
    )
    raw = (resp.choices[0].message.content or "").strip()
    # Κλασικό LLM λάθος: trailing commas πριν από ] ή } («..."θιωθούν.",\n]»)
    raw = re.sub(r",(\s*[\]}])", r"\1", raw)
    try:
        parsed = _DraftLLMResponse.model_validate_json(raw)
    except Exception as e:
        logger.warning("draft synthesis JSON parse failed on first attempt: {} — retrying with strict JSON reminder", e)
        # Μία δεύτερη προσπάθεια με υπενθύμιση για σωστό JSON
        retry_prompt = (
            "Η προηγούμενη απάντησή σου ΔΕΝ ήταν valid JSON (parse error). "
            "Επέστρεψε ΞΑΝΑ ακριβώς το ίδιο περιεχόμενο αλλά ως ΑΥΣΤΗΡΟ JSON "
            "χωρίς trailing commas, χωρίς σχόλια, χωρίς markdown.\n\n" + user_prompt
        )
        resp = await client.chat.completions.create(
            model=s.llm_model_reasoner,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": retry_prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
            max_tokens=int(s.llm_max_tokens),
            extra_body=THINKING_ENABLED,
        )
        raw = (resp.choices[0].message.content or "").strip()
        raw = re.sub(r",(\s*[\]}])", r"\1", raw)
        try:
            parsed = _DraftLLMResponse.model_validate_json(raw)
        except Exception as exc2:
            logger.error("draft synthesis JSON parse failed (after retry): {} | raw[:500]={!r}", exc2, raw[:500])
            raise ValueError(f"AI returned invalid draft JSON: {exc2}") from exc2

    usage = resp.usage
    in_tok = getattr(usage, "prompt_tokens", 0) if usage else 0
    out_tok = getattr(usage, "completion_tokens", 0) if usage else 0
    cost = estimate_cost_eur(s.llm_model_reasoner, in_tok, out_tok)

    sections = [
        DraftSection(key=sec.key, title=sec.title, content=sec.content, auto_generated=True)
        for sec in parsed.sections
    ]
    price: PriceSuggestion | None = None
    if parsed.price:
        price = PriceSuggestion(
            suggested_price_eur=parsed.price.suggested_price_eur,
            rationale=parsed.price.rationale,
            floor_price_eur=product.pricing.floor_price,
        )
    checklist = [
        ChecklistItem(label=c.label, required=c.required) for c in parsed.checklist
    ]

    logger.info(
        "synthesize_draft[{}/{}] sections={} price={} tokens={}/{} cost=€{:.4f}",
        tender.source_id, product.sku,
        len(sections),
        price.suggested_price_eur if price else None,
        in_tok, out_tok, cost,
    )
    return SynthesisResult(
        summary=parsed.summary,
        sections=sections,
        price=price,
        checklist=checklist,
        gaps=parsed.gaps,
        model=s.llm_model_reasoner,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_eur=cost,
    )


def serialize_response_for_audit(result: SynthesisResult) -> dict[str, Any]:
    return {
        "summary": result.summary,
        "sections": [s.model_dump() for s in result.sections],
        "price": result.price.model_dump() if result.price else None,
        "checklist": [c.model_dump() for c in result.checklist],
        "gaps": result.gaps,
        "model": result.model,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost_eur": result.cost_eur,
    }
