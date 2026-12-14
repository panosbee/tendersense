"""Tender summarization — concise Greek executive summary for a given tender.

Used by:
- The tender detail UI (one-shot summary cached in extra_metadata.ai_summary)
- The draft synthesizer (passes the summary as upstream context)

Design choices:
- Model: ``deepseek-v4-pro`` με thinking disabled (fast & cheap; το reasoning
  είναι overkill για σύνοψη)
- Output: plain Greek prose (NO JSON), 4-6 sentences, no fluff.
- Always Greek even if the tender body has English fragments.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.models.tender import Tender


_SYSTEM_PROMPT = (
    "Είσαι senior αναλυτής δημοσίων διαγωνισμών για την Ελλάδα. "
    "Διαβάζεις περιγραφές διαγωνισμών (συχνά νοσοκομειακών/δημοσίων προμηθειών) "
    "και παράγεις σύντομη, ακριβή σύνοψη στα Ελληνικά για στέλεχος πωλήσεων. "
    "Γράφεις 4-6 προτάσεις, καθαρά γεγονότα, ΧΩΡΙΣ marketing γλώσσα. "
    "Αν λείπει πληροφορία, λες ρητά «δεν αναφέρεται». "
    "ΠΟΤΕ μην εφευρίσκεις αριθμούς ή ημερομηνίες."
)


@dataclass(slots=True)
class SummaryResult:
    summary: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_eur: float


def _build_user_prompt(t: Tender) -> str:
    parts: list[str] = []
    parts.append(f"ΦΟΡΕΑΣ: {t.authority_name}")
    parts.append(f"ΤΙΤΛΟΣ: {t.title}")
    if t.estimated_value_eur is not None:
        parts.append(f"ΠΡΟΫΠΟΛΟΓΙΣΜΟΣ: {t.estimated_value_eur:,.2f} €")
    if t.deadline:
        parts.append(f"ΛΗΞΗ: {t.deadline.strftime('%d/%m/%Y %H:%M')}")
    if t.bid_start:
        parts.append(f"ΕΝΑΡΞΗ: {t.bid_start.strftime('%d/%m/%Y %H:%M')}")
    if t.cpv_codes:
        parts.append(f"CPV: {', '.join(t.cpv_codes)}")
    extra = t.extra_metadata or {}
    for label, key in (
        ("ΚΑΤΗΓΟΡΙΑ ΠΡΟΜΗΘΕΙΑΣ", "supply_category"),
        ("ΚΡΙΤΗΡΙΟ ΑΝΑΘΕΣΗΣ", "award_criterion"),
        ("ΤΟΠΟΣ", "location"),
        ("ΑΡΙΘΜΟΣ ΔΙΑΓΩΝΙΣΜΟΥ", "competition_number"),
    ):
        if v := extra.get(key):
            parts.append(f"{label}: {v}")
    if t.description and t.description.strip() and t.description != t.title:
        parts.append("\nΠΕΡΙΓΡΑΦΗ:\n" + t.description.strip())
    if t.items:
        parts.append("\nΕΙΔΗ:")
        for it in t.items:
            qty = f" ({it.quantity} {it.unit})" if it.quantity else ""
            parts.append(f"- {it.description}{qty}")
    parts.append(
        "\nΠαρακαλώ γράψε σύνοψη 4-6 προτάσεων: τι ζητάει, για ποιον, τι προθεσμία, "
        "οτιδήποτε σημαντικό για έναν προμηθευτή που σκέφτεται να συμμετάσχει."
    )
    return "\n".join(parts)


def _extract_message_text(message: Any) -> str:
    content = getattr(message, "content", None)
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        chunks: list[str] = []
        for part in content:
            if isinstance(part, str):
                chunks.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                chunks.append(part["text"])
        return "\n".join(chunks).strip()
    if hasattr(message, "model_dump"):
        data = message.model_dump(exclude_none=True)
        text = data.get("content") or data.get("text")
        if isinstance(text, str):
            return text.strip()
    return ""


async def summarize_tender(tender: Tender) -> SummaryResult:
    s = get_settings()
    client = get_llm_client()
    user_prompt = _build_user_prompt(tender)
    summary_max_tokens = max(1200, min(int(s.llm_max_tokens or 1600), 1600))

    last_usage = (0, 0)
    last_cost = 0.0
    for attempt in range(1, 3):
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]
        if attempt > 1:
            messages.append({
                "role": "user",
                "content": "Η προηγούμενη απάντηση ήταν κενή. Επέστρεψε μόνο την τελική σύνοψη 4-6 προτάσεων στα Ελληνικά.",
            })
        resp = await client.chat.completions.create(
            model=s.llm_model_chat,
            messages=messages,
            temperature=0.3,
            max_tokens=summary_max_tokens,
            extra_body=NO_THINKING,
        )
        message = resp.choices[0].message if resp.choices else None
        summary = _extract_message_text(message) if message else ""
        usage = resp.usage
        in_tok = getattr(usage, "prompt_tokens", 0) if usage else 0
        out_tok = getattr(usage, "completion_tokens", 0) if usage else 0
        cost = estimate_cost_eur(s.llm_model_chat, in_tok, out_tok)
        last_usage = (in_tok, out_tok)
        last_cost = cost
        if summary:
            logger.info(
                "summarize_tender[{}] tokens={}/{} cost=€{:.5f} attempt={}",
                tender.source_id, in_tok, out_tok, cost, attempt,
            )
            return SummaryResult(
                summary=summary,
                model=s.llm_model_chat,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_eur=cost,
            )
        logger.warning(
            "summarize_tender[{}] returned empty content attempt={} tokens={}/{} cost=€{:.5f}",
            tender.source_id, attempt, in_tok, out_tok, cost,
        )
    raise ValueError(
        f"Το AI επέστρεψε κενή σύνοψη μετά από 2 προσπάθειες (tokens={last_usage[0]}/{last_usage[1]}, cost=€{last_cost:.5f})."
    )


def summary_to_metadata(result: SummaryResult) -> dict[str, Any]:
    """Shape suitable for ``tender_repo.apply_detail_update`` extra_metadata merge."""
    return {
        "extra_metadata": {
            "ai_summary": result.summary,
            "ai_summary_model": result.model,
            "ai_summary_cost_eur": result.cost_eur,
        }
    }
