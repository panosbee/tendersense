"""AI compatibility gate for tender/product matches.

The numeric matcher is intentionally broad: it uses embeddings and CPV prefixes
to find candidates. This gate is the final semantic check that decides whether a
candidate is a real commercial opportunity or just superficial similarity within
the same procurement domain.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Literal, cast

import orjson
from loguru import logger
from pydantic import BaseModel, Field, ValidationError

from backend.config import get_settings
from backend.core.ai.cpv_names import ensure_cpv_cache, format_codes
from backend.core.ai.llm_client import NO_THINKING, THINKING_ENABLED, estimate_cost_eur, get_llm_client
from backend.core.ai.match_gate_feedback import (
    fetch_user_feedback_examples,
    render_examples_for_prompt,
)
from backend.models.catalog import CatalogProduct
from backend.models.match import ScoreBreakdown
from backend.models.tender import Tender

# 402 «Insufficient Balance»: το DeepSeek budget άδειασε. ΟΠΟΙΑΔΗΠΟΤΕ
# περαιτέρω κλήση gate επιστρέφει fail-fast — ΠΟΤΕ split/retry loops
# (κάθε loop μετέτρεπε 1 κλήση σε 63 και έκαιγε το balance σε ώρες).
_BALANCE_EXHAUSTED_AT: float | None = None

# Φραγή βάθους split: ένα persistent API/parse σφάλμα ΔΕΝ επιτρέπεται να
# «φουντώσει» σε δεκάδες paid κλήσεις ανά κύκλο (2^depth chunks).
_MAX_SPLIT_DEPTH = 4


def _balance_cooldown_sec() -> float:
    """Cooldown 402 πριν ξαναπροσπαθήσουμε (auto-recovery, όχι μόνιμο off)."""
    try:
        return max(0.0, float(get_settings().match_balance_retry_minutes) * 60.0)
    except Exception:  # noqa: BLE001
        return 1800.0


def balance_exhausted(now: float | None = None) -> bool:
    """True όσο διαρκεί το cooldown μετά από 402 insufficient balance."""
    if _BALANCE_EXHAUSTED_AT is None:
        return False
    cooldown = _balance_cooldown_sec()
    if cooldown <= 0:
        return False
    t = time.monotonic() if now is None else now
    if t - _BALANCE_EXHAUSTED_AT >= cooldown:
        logger.info("match_gate: balance cooldown έληξε — δοκιμάζουμε ξανά το gate")
        return False
    return True


def mark_balance_exhausted() -> None:
    global _BALANCE_EXHAUSTED_AT
    _BALANCE_EXHAUSTED_AT = time.monotonic()


def reset_balance_exhausted() -> None:
    """Χειροκίνητο reset (admin/tests) — π.χ. μετά από top-up."""
    global _BALANCE_EXHAUSTED_AT
    _BALANCE_EXHAUSTED_AT = None

Decision = Literal["compatible", "possible_equivalent", "incompatible"]
RiskLevel = Literal["low", "medium", "high"]


class _GateLLMResponse(BaseModel):
    decision: Decision
    confidence: float = Field(ge=0.0, le=1.0)
    required_item: str = ""
    offered_item: str = ""
    reason: str = ""
    matched_concepts: list[str] = Field(default_factory=list)
    missing_requirements: list[str] = Field(default_factory=list)
    risk_level: RiskLevel = "medium"


@dataclass(slots=True)
class MatchGateResult:
    decision: Decision
    confidence: float
    required_item: str = ""
    offered_item: str = ""
    reason: str = ""
    matched_concepts: list[str] = field(default_factory=list)
    missing_requirements: list[str] = field(default_factory=list)
    risk_level: RiskLevel = "medium"
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_eur: float = 0.0
    duration_ms: int = 0
    cached: bool = False

    @property
    def accepted(self) -> bool:
        s = get_settings()
        if self.decision == "incompatible":
            return False
        return self.confidence >= s.match_ai_gate_min_confidence


_SYSTEM_PROMPT = """\
Είσαι AI gate ελέγχου συμβατότητας για ελληνικούς δημόσιους διαγωνισμούς B2G.
Σκοπός σου είναι να αποφασίσεις αν ΕΝΑ συγκεκριμένο προϊόν μπορεί πραγματικά να
καλύψει αυτό που ζητά ο διαγωνισμός. Δεν κάνεις marketing και δεν προσπαθείς να
σώσεις άσχετα matches.

ΑΠΑΡΑΒΑΤΟΙ ΚΑΝΟΝΕΣ:
1. Απόρριψε matches που βασίζονται μόνο σε γενική συνάφεια του ίδιου κλάδου,
   ίδιο φορέα/υπηρεσία, broad CPV prefix ή embedding similarity. Το ότι δυο
   πράγματα ανήκουν στην ίδια ευρεία κατηγορία (π.χ. «υλικά καθαριότητας»,
   «εξοπλισμός γραφείου», «μηχανολογικός εξοπλισμός») ΔΕΝ σημαίνει ότι το
   συγκεκριμένο προϊόν καλύπτει τον συγκεκριμένο διαγωνισμό.
2. Δέξου ελληνικά/αγγλικά ισοδύναμα και τεχνικά ακρωνύμια όταν δείχνουν την ίδια
   λειτουργική κατηγορία: π.χ. CGM = continuous glucose monitoring = συνεχής
   καταγραφή/παρακολούθηση γλυκόζης αίματος, ή UPS = uninterruptible power supply
   = αδιάλειπτη παροχή ρεύματος.
3. Αν το προϊόν είναι λειτουργικά κοντινό αλλά υπάρχει τεχνική διαφορά που μπορεί
   να θέλει έλεγχο, βάλε decision="possible_equivalent", όχι incompatible.
    Παράδειγμα: διαγωνισμός για «μετρητή συνεχούς καταγραφής σακχάρου με τεχνολογία flash»
    και προϊόν Dexcom One+ real-time CGM είναι possible_equivalent με risk_level="medium"
    ή "high" λόγω flash vs real-time, όχι αυτόματη απόρριψη.
4. Αν η ζητούμενη κατηγορία είναι άλλη, απόρριψε ακόμα κι αν κάποιες λέξεις μοιάζουν.
   Παραδείγματα απόρριψης (κλάδος-agnostic):
   - «Servers & δικτυακός εξοπλισμός data center» vs «σταθεροί υπολογιστές γραφείου».
   - «Τσιμέντο Portland IV 42.5N» vs «έτοιμο σκυρόδεμα C20/25 με αντλία».
   - «Νωπά κρέατα & πουλερικά (ψυγείο)» vs «κοτόπουλο κατεψυγμένο βιομηχανικής κοπής».
   - «Καλώδιο ηλεκτροδίου εξωτερικού βηματοδότη» vs φυσικοθεραπευτικός ηλεκτροδιεγέρτης.
5. «Πίσω από τις λέξεις»: ψάξε τι ΥΠΟΝΟΕΙ ο διαγωνισμός πέρα από τις λέξεις — π.χ.
   «ψηφιοποίηση αρχείου» υπονοεί σαρωτές + λογισμικό + αποθήκευση + υπηρεσίες,
   «αναβάθμιση ασφαλείας» υπονοεί εγκατάσταση + υποστήριξη + εκπαίδευση. Κατέγραψε
   στο matched_concepts τις έννοιες/ικανότητες που συνδέουν τις δύο πλευρές ακόμη κι
   αν δεν εμφανίζονται αυτολεξεί (π.χ. «απολύμανση» ↔ «καθαριότητα χώρων»).
6. Μην χρησιμοποιείς το numeric score ως απόδειξη. Χρησιμοποίησέ το μόνο ως context.
7. Αν λείπουν κρίσιμες απαιτήσεις από το προϊόν, κατέγραψέ τες στο missing_requirements.
8. Επιστρέφεις ΜΟΝΟ valid JSON, χωρίς markdown.
9. Όταν η διαθέσιμη περιγραφή του διαγωνισμού είναι ελάχιστη ή κρυπτική (π.χ.
   μόνο κωδικός προϊόντος όπως «DXH DILUENT» ή κολοβωμένος τίτλος) αλλά ο
   ΚΑΤΑΧΩΡΗΜΕΝΟΣ CPV ταυτίζεται ΑΚΡΙΒΩΣ με CPV του προϊόντος (ίδιος 8ψήφιος
   κωδικός), ο CPV είναι ΔΟΜΗΜΕΝΗ απόδειξη από την αναθέτουσα αρχή: αποφάσισε
   compatible ή possible_equivalent, ΟΧΙ incompatible — εκτός αν υπάρχει ρητή
   ένδειξη διαφορετικού αντικειμένου. Όταν ο CPV ταιριάζει μόνο στο 6ψήφιο
   επίπεδο, κρίνε κανονικά από το κείμενο.
10. CPV OVERLAP: Αν το CPV του προϊόντος και του διαγωνισμού μοιράζονται το
    ίδιο 4ψήφιο (ή 6ψήφιο) root — π.χ. 7221xxxx και 7221yyyy — θεώρησέ το
    τουλάχιστον possible_equivalent, εκτός αν οι περιγραφές είναι σαφώς
    άσχετες. Μην απορρίπτεις επειδή αλλάζει η λέξη (σχεδιασμός / ανάπτυξη /
    υποστήριξη / εγκατάσταση): είναι συναφείς υπηρεσίες της ίδιας
    οικογένειας. Το incompatible προορίζεται για σαφώς διαφορετικό
    αντικείμενο, όχι για διαφορετική απόχρωση της ίδιας υπηρεσίας.

JSON schema:
{
  "decision": "compatible" | "possible_equivalent" | "incompatible",
  "confidence": number 0..1,
  "required_item": "τι ζητά ο διαγωνισμός σε 1 φράση",
  "offered_item": "τι είναι το προϊόν σε 1 φράση",
  "reason": "σύντομη αιτιολόγηση στα Ελληνικά",
  "matched_concepts": ["έννοιες/όροι που όντως ταιριάζουν — και συσχετιζόμενες έννοιες πίσω από τις λέξεις"],
  "missing_requirements": ["κρίσιμες απαιτήσεις που λείπουν ή θέλουν επιβεβαίωση"],
  "risk_level": "low" | "medium" | "high"
}
"""


def _safe_parse_json(content: str) -> dict:
    content = content.strip()
    if content.startswith("```"):
        content = content.strip("`")
        if content.lower().startswith("json"):
            content = content[4:].strip()
    try:
        return orjson.loads(content)
    except Exception:
        pass
    try:
        return json.loads(content)
    except Exception:
        pass
    try:
        # Control characters (raw newlines/tabs) μέσα σε strings — συχνό
        # σε LLM outputs με ελληνικό κείμενο. Το strict=False τα δέχεται.
        return json.loads(content, strict=False)
    except Exception:
        # Truncated JSON recovery: try to salvage the leading fields by
        # closing the structure at the last complete key/value pair.
        salvaged = _try_salvage_truncated_json(content)
        if salvaged is not None:
            return salvaged
        raise


def _try_salvage_truncated_json(content: str) -> dict | None:
    """Best-effort recovery for JSON truncated mid-string by max_tokens.

    Walks the prefix and keeps only complete top-level key:value pairs,
    then closes the object. Returns None if recovery fails.
    """
    if not content.startswith("{"):
        return None
    # Find the last complete "value," boundary inside the top-level object.
    # We track string state so commas inside strings don't confuse us.
    depth = 0
    in_string = False
    escape = False
    last_safe_comma = -1
    for i, ch in enumerate(content):
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
        elif ch == "," and depth == 1:
            last_safe_comma = i
    if last_safe_comma < 0:
        return None
    candidate = content[:last_safe_comma] + "}"
    try:
        return json.loads(candidate)
    except Exception:
        return None


def _clip(value: str, limit: int) -> str:
    value = (value or "").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 20].rstrip() + "\n...[truncated]"


def _tender_context(tender: Tender, *, max_chars: int) -> str:
    parts: list[str] = [
        f"Φορέας: {tender.authority_name}",
        f"Τίτλος: {tender.title}",
    ]
    if tender.cpv_codes:
        parts.append(f"CPV: {format_codes(tender.cpv_codes)}")
    if tender.estimated_value_eur is not None:
        parts.append(f"Προϋπολογισμός: {tender.estimated_value_eur:,.2f} €")
    if tender.description and tender.description != tender.title:
        parts.append("Περιγραφή/απαιτήσεις:\n" + tender.description)
    # Φ1.1 — το enriched κείμενο (public detail page / Διαύγεια PDF) περιέχει
    # προδιαγραφές, όρους και «κρυμμένες» απαιτήσεις που δεν υπάρχουν στον
    # τίτλο. Μπαίνει πριν τα είδη ώστε να μη χάνεται στο truncation.
    enriched = (tender.enriched_text or "").strip()
    if enriched and enriched not in (tender.description or ""):
        parts.append("Πλήρες κείμενο διακήρυξης:\n" + enriched)
    if tender.items:
        parts.append("Είδη:")
        for item in tender.items[:20]:
            qty = f" ({item.quantity} {item.unit or ''})" if item.quantity else ""
            cpv = f" CPV: {format_codes(item.cpv_codes)}" if item.cpv_codes else ""
            parts.append(f"- {item.description}{qty}{cpv}")
    extra = tender.extra_metadata or {}
    for label, key in (
        ("Κατηγορία προμήθειας", "supply_category"),
        ("Κριτήριο ανάθεσης", "award_criterion"),
        ("Τίτλος/περιγραφή", "title_description"),
        ("Τύπος σύμβασης", "manifestContractType"),
    ):
        if v := extra.get(key):
            parts.append(f"{label}: {v}")
    return _clip("\n".join(parts), max_chars)


def _product_context(product: CatalogProduct, *, max_chars: int) -> str:
    parts: list[str] = [
        f"SKU: {product.sku}",
        f"Όνομα: {product.name}",
    ]
    if getattr(product, "kind", "product") == "service":
        parts.append("Είδος: ΥΠΗΡΕΣΙΑ/ΕΡΓΟ (όχι φυσικό προϊόν — κρίνε κάλυψη αντικειμένου, όχι SKU)")
    if product.manufacturer:
        parts.append(f"Κατασκευαστής: {product.manufacturer}")
    if product.category:
        parts.append(f"Κατηγορία: {product.category}")
    if product.description:
        parts.append(f"Περιγραφή: {product.description}")
    if product.technical_specs:
        parts.append("Τεχνικά χαρακτηριστικά:\n" + product.technical_specs)
    if product.effective_synonyms:
        parts.append("Συνώνυμα/ισοδύναμοι όροι: " + ", ".join(product.effective_synonyms[:40]))
    if product.ai_generated_keywords:
        parts.append("AI keywords: " + ", ".join(product.ai_generated_keywords[:40]))
    if product.ai_generated_cpv:
        parts.append("CPV προϊόντος: " + format_codes(product.ai_generated_cpv))
    # Φ1.1 — σύνοψη γνώσης από τα τεκμήρια (datasheets/manuals): κάνει το
    # gate να βλέπει πραγματικές ιδιότητες, όχι μόνο όνομα/κατηγορία.
    if product.knowledge_summary:
        parts.append("Σύνοψη τεκμηρίων: " + product.knowledge_summary)
    return _clip("\n".join(parts), max_chars)


_DIGEST_CACHE: dict[str, tuple[float, str]] = {}


async def _tender_digest(tender: Tender) -> str:
    """Σύνοψη ανάλυσης διακήρυξης από τον Analyzer (RAG-backed) για το gate.

    Ο gate βλέπει μόνο δομημένα πεδία + enriched clip· σε μεγάλα τεύχη
    χάνει τα υπόλοιπα. Εδώ παίρνει compact digest: αντικείμενο (items),
    απαιτούμενα δικαιολογητικά, εγγυήσεις και κρίσιμους όρους — ό,τι
    εξήγαγε ο Analyzer από το ΠΛΗΡΕΣ τεύχος. Cached 10'.
    """
    if tender.id is None:
        return ""
    key = f"{tender.source}:{tender.source_id}"
    cached = _DIGEST_CACHE.get(key)
    if cached and time.monotonic() - cached[0] < 600:
        return cached[1]
    digest = ""
    try:
        from backend.db.mongo import get_db

        docs = await (
            get_db()["agent_reports"]
            .find(
                {"tender_id": tender.id, "kind": "tender_analyzer", "status": "completed"},
                {"payload": 1},
            )
            .sort("updated_at", -1)
            .limit(1)
            .to_list(1)
        )
        payload = (docs[0].get("payload") if docs else {}) or {}
        parts: list[str] = []
        items = payload.get("extracted_items") or []
        if items:
            parts.append(
                "Αντικείμενο: "
                + "; ".join((i.get("description") or "")[:90] for i in items[:10])
            )
        reqs = payload.get("required_documents") or []
        if reqs:
            parts.append(
                "Απαιτούμενα δικαιολογητικά: "
                + "; ".join((r.get("name") or "")[:70] for r in reqs[:10])
            )
        guarantees = payload.get("guarantees") or []
        if guarantees:
            g_labels = []
            for g in guarantees[:5]:
                bits = [str(g.get("kind") or "εγγύηση")]
                if g.get("percentage") is not None:
                    bits.append(f"{g['percentage']}%")
                if g.get("amount_eur") is not None:
                    bits.append(f"{g['amount_eur']:,.0f}€".replace(",", "."))
                g_labels.append(" ".join(bits))
            parts.append("Εγγυήσεις: " + "; ".join(g_labels))
        killers = payload.get("killer_clauses") or []
        if killers:
            parts.append(
                "Κρίσιμοι όροι: "
                + "; ".join(
                    f"[{k.get('severity')}] {(k.get('description') or '')[:100]}"
                    for k in killers[:6]
                )
            )
        digest = "\n".join(parts)[:2200]
    except Exception as exc:  # noqa: BLE001
        logger.warning("match_gate: tender digest failed for {}: {}", tender.source_id, exc)
    _DIGEST_CACHE[key] = (time.monotonic(), digest)
    return digest


def _build_user_prompt(
    *,
    product: CatalogProduct,
    tender: Tender,
    breakdown: ScoreBreakdown,
    feedback_block: str = "",
    tender_digest: str = "",
) -> str:
    s = get_settings()
    half = max(1200, s.match_ai_gate_max_context_chars // 2)
    sections = [
        "=== ΔΙΑΓΩΝΙΣΜΟΣ ===",
        _tender_context(tender, max_chars=half),
    ]
    if tender_digest:
        sections.append("")
        sections.append("=== ΣΥΝΟΨΗ ΑΝΑΛΥΣΗΣ ΔΙΑΚΗΡΥΞΗΣ (Analyzer — από το ΠΛΗΡΕΣ τεύχος) ===")
        sections.append(tender_digest)
    sections.extend([
        "",
        "=== ΠΡΟΪΟΝ ΚΑΤΑΛΟΓΟΥ ===",
        _product_context(product, max_chars=half),
        "",
    ])
    if feedback_block:
        sections.append(feedback_block)
    sections.extend([
        "=== NUMERIC SHORTLIST SCORE (μόνο context, όχι απόδειξη) ===",
        f"final={breakdown.final:.2f} embed={breakdown.embed:.2f} rerank={breakdown.rerank:.2f} ai_conf={breakdown.ai_confidence:.2f} cpv={breakdown.cpv:.2f} keyword={breakdown.keyword:.2f}",
        "matched_cpv_codes=" + ", ".join(breakdown.matched_cpv_codes or []),
        "matched_keywords=" + ", ".join(breakdown.matched_keywords or []),
        "",
        "Αποφάσισε αν αυτό είναι πραγματικό product/tender match.",
    ])
    return "\n".join(sections)


async def evaluate_match_gate(
    *, product: CatalogProduct, tender: Tender, breakdown: ScoreBreakdown
) -> MatchGateResult:
    s = get_settings()
    client = get_llm_client()
    model = s.llm_model_reasoner

    # Few-shot learning: pull recent user decisions for the same product
    feedback_block = ""
    if product.user_id is not None and product.id is not None:
        try:
            examples = await fetch_user_feedback_examples(
                user_id=product.user_id, product_id=product.id
            )
            feedback_block = render_examples_for_prompt(examples)
            if examples:
                logger.debug(
                    "match_gate: injected {} few-shot examples for user={} product={}",
                    len(examples), product.user_id, product.sku,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("match_gate: failed to load feedback examples: {}", exc)

    await ensure_cpv_cache()  # CPV knowledge: επίσημες περιγραφές στο prompt
    prompt = _build_user_prompt(
        product=product, tender=tender, breakdown=breakdown,
        feedback_block=feedback_block,
        tender_digest=await _tender_digest(tender),
    )
    result = await _gate_call(
        client=client, model=model, prompt=prompt,
        timeout_s=s.match_ai_gate_timeout_sec,
        max_tokens=4000,
        tender=tender, product=product,
    )

    # ── Two-pass reasoning escalation ──────────────────────────────────────
    # Ambiguous first verdicts get a second opinion with explicit step-by-step
    # reasoning. The second verdict wins (tokens/cost accumulate).
    if (
        s.match_ai_gate_two_pass_enabled
        and s.match_ai_gate_two_pass_lo <= result.confidence < s.match_ai_gate_two_pass_hi
        and result.decision != "incompatible"
    ):
        second_prompt = (
            prompt
            + "\n\n"
            + "=== ΔΕΥΤΕΡΗ ΓΝΩΜΗ (second pass) ===\n"
            + "Η πρώτη σου εκτίμηση ήταν "
            + f"{result.decision} με confidence {result.confidence:.2f}. "
            + "Σκέψου ΒΗΜΑ-ΒΗΜΑ πριν απαντήσεις:\n"
            + "1. Τι ακριβώς ζητά ο διαγωνισμός (κατηγορία, τεχνικά, ποσότητες);\n"
            + "2. Τι ακριβώς προσφέρει το προϊόν;\n"
            + "3. Καλύπτονται ΟΛΕΣ οι κρίσιμες απαιτήσεις; Ποιες όχι;\n"
            + "4. Θα το δήλωνε ο πωλητής ως πραγματική προσφορά;\n"
            + "Απάντησε ΜΕ ΑΙΤΙΟΛΟΓΗΜΕΝΗ οριστική κρίση. Αν η προηγούμενη "
            + "εκτίμηση ήταν σωστή κράτησέ την, αλλιώς διόρθωσέ την — "
            + "η νέα απάντησή σου είναι η τελική."
        )
        second = await _gate_call(
            client=client, model=model, prompt=second_prompt,
            timeout_s=s.match_ai_gate_timeout_sec,
            max_tokens=8000,
            tender=tender, product=product,
        )
        logger.info(
            "match AI gate second pass tender={} product={}: {} {:.2f} -> {} {:.2f}",
            tender.source_id, product.sku,
            result.decision, result.confidence,
            second.decision, second.confidence,
        )
        result = MatchGateResult(
            decision=second.decision,
            confidence=second.confidence,
            required_item=second.required_item,
            offered_item=second.offered_item,
            reason=second.reason,
            matched_concepts=second.matched_concepts,
            missing_requirements=second.missing_requirements,
            risk_level=second.risk_level,
            model=model,
            input_tokens=result.input_tokens + second.input_tokens,
            output_tokens=result.output_tokens + second.output_tokens,
            cost_eur=result.cost_eur + second.cost_eur,
            duration_ms=result.duration_ms + second.duration_ms,
        )

    logger.info(
        "match AI gate tender={} product={} decision={} confidence={:.2f} cost=€{:.5f}",
        tender.source_id, product.sku, result.decision, result.confidence, result.cost_eur,
    )
    return result


async def _gate_call(
    *,
    client,
    model: str,
    prompt: str,
    timeout_s: float,
    max_tokens: int,
    tender: Tender,
    product: CatalogProduct,
    system_prompt: str | None = None,
) -> MatchGateResult:
    """One LLM gate call with defensive parsing (fails closed on parse error).

    ``system_prompt``: override για το Review Board (εξειδικευμένοι reviewers)
    — default το κλασικό _SYSTEM_PROMPT.
    """
    started = time.perf_counter()
    resp = await asyncio.wait_for(
        client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt or _SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
            max_tokens=max_tokens,
            # Thinking OFF: το reasoning τρώει το token budget και το JSON
            # κόβεται (finish_reason=length → parse error → σιωπηρή
            # απόρριψη). Η ποιότητα εξασφαλίζεται από το two-pass escalation.
            extra_body=NO_THINKING,
        ),
        timeout=timeout_s,
    )
    duration_ms = int((time.perf_counter() - started) * 1000)
    usage = resp.usage
    input_tokens = getattr(usage, "prompt_tokens", 0) or 0
    output_tokens = getattr(usage, "completion_tokens", 0) or 0
    cost = estimate_cost_eur(model, input_tokens, output_tokens)
    content = (resp.choices[0].message.content or "").strip()
    finish_reason = getattr(resp.choices[0], "finish_reason", None)
    try:
        parsed = _GateLLMResponse.model_validate(_safe_parse_json(content))
    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
        logger.warning(
            "match AI gate invalid JSON for tender={} product={} (finish_reason={}): {} :: {!r}",
            tender.source_id, product.sku, finish_reason, exc, content[:300],
        )
        # Parse failure ≠ real rejection. Mark as low-confidence incompatible so
        # the match is NOT persisted, but use confidence=0 so it doesn't poison
        # the few-shot history with a fake "user dismissed" signal.
        return MatchGateResult(
            decision="incompatible",
            confidence=0.0,
            reason=f"AI gate parse error (finish_reason={finish_reason}). Δεν αποθηκεύεται.",
            risk_level="high",
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_eur=cost,
            duration_ms=duration_ms,
        )
    return MatchGateResult(
        decision=parsed.decision,
        confidence=parsed.confidence,
        required_item=parsed.required_item.strip(),
        offered_item=parsed.offered_item.strip(),
        reason=parsed.reason.strip(),
        matched_concepts=[x.strip() for x in parsed.matched_concepts if x.strip()],
        missing_requirements=[x.strip() for x in parsed.missing_requirements if x.strip()],
        risk_level=parsed.risk_level,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_eur=cost,
        duration_ms=duration_ms,
    )


__all__ = ["MatchGateResult", "evaluate_match_gate", "evaluate_match_gate_batch"]


# ── Batched evaluation (1 LLM call per product × N tenders) ────────────────

_BATCH_SYSTEM_PROMPT = """\
Είσαι AI gate ελέγχου συμβατότητας για ελληνικούς δημόσιους διαγωνισμούς B2G.
Σου δίνεται ΕΝΑ προϊόν καταλόγου και ΛΙΣΤΑ από διαγωνισμούς υποψηφίους.
Για ΚΑΘΕ διαγωνισμό αποφασίζεις αν το προϊόν μπορεί πραγματικά να καλύψει
αυτό που ζητείται. Δεν κάνεις marketing και δεν προσπαθείς να σώσεις άσχετα
matches.

ΑΠΑΡΑΒΑΤΟΙ ΚΑΝΟΝΕΣ:
1. Απόρριψε matches που βασίζονται μόνο σε γενική συνάφεια του ίδιου κλάδου,
   ίδιο φορέα/υπηρεσία, broad CPV prefix ή embedding similarity.
2. Δέξου ελληνικά/αγγλικά ισοδύναμα και τεχνικά ακρωνύμια όταν δείχνουν την
   ίδια λειτουργική κατηγορία (π.χ. CGM = continuous glucose monitoring =
   συνεχής καταγραφή γλυκόζης, UPS = αδιάλειπτη παροχή ρεύματος).
3. Αν το προϊόν είναι λειτουργικά κοντινό αλλά υπάρχει τεχνική διαφορά που
   θέλει έλεγχο, βάλε decision="possible_equivalent" με risk_level ανάλογο.
4. Αν η ζητούμενη κατηγορία είναι άλλη, απόρριψε ακόμα κι αν κάποιες λέξεις
   μοιάζουν.
4β. CPV OVERLAP: Αν το CPV του προϊόντος και του διαγωνισμού μοιράζονται το
   ίδιο 4ψήφιο (ή 6ψήφιο) root — π.χ. 7221xxxx και 7221yyyy — θεώρησέ το
   τουλάχιστον possible_equivalent, εκτός αν οι περιγραφές είναι σαφώς
   άσχετες. Μην απορρίπτεις επειδή αλλάζει η λέξη (σχεδιασμός / ανάπτυξη /
   υποστήριξη / εγκατάσταση): είναι συναφείς υπηρεσίες της ίδιας
   οικογένειας. Το incompatible προορίζεται για σαφώς διαφορετικό
   αντικείμενο, όχι για διαφορετική απόχρωση της ίδιας υπηρεσίας.
5. Μην χρησιμοποιείς το numeric score ως απόδειξη — μόνο ως context.
6. Αν λείπουν κρίσιμες απαιτήσεις, πες το πολύ σύντομα στο reason.
7. Επιστρέφεις ΜΟΝΟ minified valid JSON με τη μορφή:
{"results":{"c000":["compatible",0.95,"ίδια λειτουργική κατηγορία","low"]}}
Κάθε value είναι array: [decision, confidence, reason, risk_level].
Το decision είναι ΥΠΟΧΡΕΩΤΙΚΑ ένα από: compatible, possible_equivalent, incompatible.
Μη γράψεις rejected, reject, no_match ή άλλες τιμές. Για απόρριψη γράφεις incompatible.
Το reason πρέπει να είναι έως 8 λέξεις.
Πρέπει να συμπεριλάβεις ΑΠΟΛΥΤΩΣ ΟΛΑ τα candidate_ids που σου δόθηκαν, ένα
entry για τον καθένα. Καμία παράλειψη. Μην βάζεις markdown, whitespace, άλλα fields.
"""


class _BatchItemResponse(BaseModel):
    candidate_id: str
    decision: Decision
    confidence: float = Field(ge=0.0, le=1.0)
    required_item: str = ""
    offered_item: str = ""
    reason: str = ""
    matched_concepts: list[str] = Field(default_factory=list)
    missing_requirements: list[str] = Field(default_factory=list)
    risk_level: RiskLevel = "medium"


class _BatchLLMResponse(BaseModel):
    results: list[_BatchItemResponse] = Field(default_factory=list)


def _normalize_decision(value: str) -> Decision:
    normalized = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "compatible": "compatible",
        "match": "compatible",
        "accepted": "compatible",
        "accept": "compatible",
        "possible_equivalent": "possible_equivalent",
        "possible": "possible_equivalent",
        "maybe": "possible_equivalent",
        "partial": "possible_equivalent",
        "incompatible": "incompatible",
        "rejected": "incompatible",
        "reject": "incompatible",
        "no_match": "incompatible",
        "not_compatible": "incompatible",
        "irrelevant": "incompatible",
    }
    return cast(Decision, aliases.get(normalized, "incompatible"))


def _normalize_risk(value: str) -> RiskLevel:
    normalized = str(value or "").strip().lower()
    if normalized in {"low", "medium", "high"}:
        return cast(RiskLevel, normalized)
    return "medium"


def _parse_batch_llm_response(content: str) -> _BatchLLMResponse:
    data = _safe_parse_json(content)
    raw_results = data.get("results") if isinstance(data, dict) else None
    if isinstance(raw_results, dict):
        items: list[_BatchItemResponse] = []
        for candidate_id, value in raw_results.items():
            try:
                if isinstance(value, list):
                    decision = _normalize_decision(str(value[0]) if len(value) > 0 else "incompatible")
                    confidence = float(value[1]) if len(value) > 1 else 0.0
                    reason = str(value[2]) if len(value) > 2 else ""
                    risk_level = _normalize_risk(str(value[3]) if len(value) > 3 else "medium")
                    items.append(_BatchItemResponse(
                        candidate_id=str(candidate_id),
                        decision=decision,
                        confidence=confidence,
                        reason=reason,
                        risk_level=risk_level,
                    ))
                elif isinstance(value, dict):
                    if "decision" in value:
                        value = {**value, "decision": _normalize_decision(str(value["decision"]))}
                    if "risk_level" in value:
                        value = {**value, "risk_level": _normalize_risk(str(value["risk_level"]))}
                    items.append(_BatchItemResponse(candidate_id=str(candidate_id), **value))
            except Exception:
                continue
        return _BatchLLMResponse(results=items)
    return _BatchLLMResponse.model_validate(data)


def _build_batch_user_prompt(
    *,
    product: CatalogProduct,
    candidates: list[tuple[str, Tender, ScoreBreakdown]],
    feedback_block: str = "",
    digests: dict[str, str] | None = None,
) -> str:
    s = get_settings()
    sections: list[str] = [
        "=== ΠΡΟΪΟΝ ΚΑΤΑΛΟΓΟΥ ===",
        _product_context(product, max_chars=s.match_ai_gate_batch_product_chars),
        "",
    ]
    if feedback_block:
        sections.append(feedback_block)
    sections.append("=== ΥΠΟΨΗΦΙΟΙ ΔΙΑΓΩΝΙΣΜΟΙ ===")
    for cid, tender, breakdown in candidates:
        sections.append(f"--- candidate_id: {cid} ---")
        sections.append(_tender_context(tender, max_chars=s.match_ai_gate_batch_tender_chars))
        digest = (digests or {}).get(f"{tender.source}:{tender.source_id}")
        if digest:
            sections.append("ΣΥΝΟΨΗ ΑΝΑΛΥΣΗΣ (πλήρες τεύχος): " + digest[:1400])
        sections.append(
            f"numeric: final={breakdown.final:.2f} embed={breakdown.embed:.2f} "
            f"rerank={breakdown.rerank:.2f}"
        )
        sections.append("")
    sections.append(
        "Επιστροφή: JSON object με κλειδί 'results' που να περιέχει ΟΛΑ τα "
        f"{len(candidates)} candidates που σου δόθηκαν, χωρίς παραλείψεις."
    )
    return "\n".join(sections)


async def evaluate_match_gate_batch(
    *,
    product: CatalogProduct,
    candidates: list[tuple[Tender, ScoreBreakdown]],
) -> dict[str, MatchGateResult]:
    """Score ``candidates`` (all for the SAME product) in chunks via the LLM.

    Returns a dict keyed by ``f"{tender.source}:{tender.source_id}"``.
    Missing entries (LLM did not return that candidate) are filled with a
    safe ``incompatible`` placeholder so the caller does not persist them.
    """
    s = get_settings()
    if not candidates:
        return {}

    await ensure_cpv_cache()  # CPV knowledge στα batch prompts
    client = get_llm_client()
    model = s.llm_model_reasoner

    # ── Tender digests (Analyzer, RAG-backed) — μία φορά ανά tender ──
    unique_tenders: dict[str, Tender] = {
        f"{t.source}:{t.source_id}": t for t, _bd in candidates
    }
    digests: dict[str, str] = {}
    if unique_tenders:
        try:
            values = await asyncio.gather(
                *(_tender_digest(t) for t in unique_tenders.values())
            )
            digests = {
                k: v for k, v in zip(unique_tenders.keys(), values, strict=False) if v
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("match_gate_batch: digest prefetch failed: {}", exc)
            digests = {}

    import hashlib

    def _digest_finger(t: Tender) -> str:
        d = digests.get(f"{t.source}:{t.source_id}") or ""
        return hashlib.sha1(d.encode("utf-8")).hexdigest()[:8] if d else ""

    # ── Gate cache ──
    # Το ίδιο ζεύγος (προϊόν × διαγωνισμός) με ΑΜΕΤΑΒΛΗΤΑ inputs ΔΕΝ
    # ξαναστέλνεται στο LLM — κάθε crawl κύκλος έστελνε ΟΛΑ τα ζεύγη
    # ξανά και ξανά (32k+ κλήσεις/72h). Cached απόφαση = μηδέν κόστος.
    # Το digest fingerprint μπαίνει στο key: όταν ο Analyzer παράγει νέο
    # digest (πλήρες τεύχος), το ζεύγος επαναξιολογείται με τη νέα γνώση.
    from backend.db.mongo import get_db

    db = get_db()
    results: dict[str, MatchGateResult] = {}
    fresh: list[tuple[Tender, ScoreBreakdown, str]] = []
    cache_docs: dict[str, dict] = {}

    def _finger(ts: Any) -> str:
        try:
            v = getattr(ts, "updated_at", None)
            return str(v.isoformat()) if v else ""
        except Exception:  # noqa: BLE001
            return ""

    cache_keys = [
        f"{product.id}:{t.source}:{t.source_id}:{_finger(t)}:{_finger(product)}:{_digest_finger(t)}"
        for t, _bd in candidates
    ]
    if cache_keys:
        cursor = db["match_gate_cache"].find({"_id": {"$in": cache_keys}})
        cache_docs = {d["_id"]: d async for d in cursor}
    for (tender, breakdown), ck in zip(candidates, cache_keys):
        doc = cache_docs.get(ck)
        if doc and doc.get("finger") == ck:
            results[f"{tender.source}:{tender.source_id}"] = MatchGateResult(
                decision=doc.get("decision"),
                confidence=doc.get("confidence"),
                required_item=doc.get("required_item"),
                offered_item=doc.get("offered_item"),
                reason=doc.get("reason"),
                matched_concepts=doc.get("matched_concepts") or [],
                missing_requirements=doc.get("missing_requirements") or [],
                risk_level=doc.get("risk_level"),
                model=doc.get("model"),
                cached=True,
            )
        else:
            fresh.append((tender, breakdown, ck))

    # Few-shot user feedback (same as single gate)
    feedback_block = ""
    if product.user_id is not None and product.id is not None:
        try:
            examples = await fetch_user_feedback_examples(
                user_id=product.user_id, product_id=product.id
            )
            feedback_block = render_examples_for_prompt(examples)
        except Exception as exc:  # noqa: BLE001
            logger.warning("match_gate_batch: failed to load feedback examples: {}", exc)

    # Build (id, tender, breakdown) tuples — id is unique per call
    indexed: list[tuple[str, Tender, ScoreBreakdown]] = []
    id_to_key: dict[str, str] = {}
    for tender, breakdown, _ck in fresh:
        cid = f"c{len(indexed):03d}"
        indexed.append((cid, tender, breakdown))
        id_to_key[cid] = f"{tender.source}:{tender.source_id}"

    batch_size = max(1, int(s.match_ai_gate_batch_size))
    chunks = [indexed[i:i + batch_size] for i in range(0, len(indexed), batch_size)]

    sem = asyncio.Semaphore(max(1, int(s.match_ai_gate_batch_concurrency)))

    def _mark_chunk_failed(
        chunk: list[tuple[str, Tender, ScoreBreakdown]],
        reason: str,
    ) -> None:
        for cid, _tender, _bd in chunk:
            key = id_to_key[cid]
            results[key] = MatchGateResult(
                decision="incompatible",
                confidence=0.0,
                reason=reason,
                risk_level="high",
                model=model,
            )

    async def _run_chunk(
        chunk: list[tuple[str, Tender, ScoreBreakdown]],
        *,
        attempt: int = 0,
    ) -> None:
        if balance_exhausted():
            _mark_chunk_failed(chunk, "AI gate unavailable (402 insufficient balance)")
            return
        prompt = _build_batch_user_prompt(
            product=product, candidates=chunk, feedback_block=feedback_block,
            digests=digests,
        )
        max_tokens = min(
            int(s.llm_max_tokens),
            max(2600, 900 + len(chunk) * 700),
        )
        started = time.perf_counter()
        try:
            async with sem:
                logger.info(
                    "match_gate_batch: starting DeepSeek LLM product={} model={} chunk_size={} attempt={} max_tokens={}",
                    product.sku, model, len(chunk), attempt + 1, max_tokens,
                )
                resp = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=model,
                        messages=[
                            {"role": "system", "content": _BATCH_SYSTEM_PROMPT},
                            {"role": "user", "content": prompt},
                        ],
                        response_format={"type": "json_object"},
                        temperature=0.0,
                        max_tokens=max_tokens,
                        # Thinking DISABLED στο batch: με 32 candidates το
                        # reasoning έτρωγε το budget και το JSON κοβόταν
                        # (finish_reason=length → parse error → όλα
                        # incompatible). Το single gate κρατάει thinking.
                        extra_body=NO_THINKING,
                    ),
                    timeout=s.match_ai_gate_batch_timeout_sec,
                )
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            # 402 «Insufficient Balance» ΔΕΝ διορθώνεται με split/retry —
            # αλλιώς κάθε κύκλος μετατρέπεται σε 63 κλήσεις ανά chunk και
            # καίει το budget σε λίγες ώρες.
            if "402" in msg or "insufficient" in msg.lower():
                mark_balance_exhausted()
                logger.error(
                    "match_gate_batch: INSUFFICIENT BALANCE — gate stopped "
                    "(χωρίς split/retry): {}",
                    exc,
                )
                _mark_chunk_failed(chunk, "AI gate unavailable (402 insufficient balance)")
                return
            if len(chunk) > 1 and attempt < _MAX_SPLIT_DEPTH:
                mid = max(1, len(chunk) // 2)
                logger.warning(
                    "match_gate_batch: LLM call failed product={} chunk={} attempt={} — splitting: {}",
                    product.sku, len(chunk), attempt + 1, exc,
                )
                await asyncio.gather(
                    _run_chunk(chunk[:mid], attempt=attempt + 1),
                    _run_chunk(chunk[mid:], attempt=attempt + 1),
                )
                return
            logger.warning(
                "match_gate_batch: LLM call failed product={} chunk={}: {}",
                product.sku, len(chunk), exc,
            )
            _mark_chunk_failed(chunk, f"AI gate batch error: {exc}")
            return

        duration_ms = int((time.perf_counter() - started) * 1000)
        usage = resp.usage
        input_tokens = getattr(usage, "prompt_tokens", 0) or 0
        output_tokens = getattr(usage, "completion_tokens", 0) or 0
        cost = estimate_cost_eur(model, input_tokens, output_tokens)
        message = resp.choices[0].message
        content = (message.content or "").strip()
        finish_reason = getattr(resp.choices[0], "finish_reason", None)

        try:
            if not content:
                raise ValueError("empty LLM content")
            parsed = _parse_batch_llm_response(content)
        except (ValidationError, ValueError, json.JSONDecodeError) as exc:
            if len(chunk) > 1 and attempt < _MAX_SPLIT_DEPTH:
                mid = max(1, len(chunk) // 2)
                logger.warning(
                    "match_gate_batch: invalid JSON product={} chunk={} attempt={} finish={} — splitting: {} :: {!r}",
                    product.sku, len(chunk), attempt + 1, finish_reason, exc, content[:220],
                )
                await asyncio.gather(
                    _run_chunk(chunk[:mid], attempt=attempt + 1),
                    _run_chunk(chunk[mid:], attempt=attempt + 1),
                )
                return
            logger.warning(
                "match_gate_batch: invalid JSON for product={} chunk={} (finish={}): {} :: {!r}",
                product.sku, len(chunk), finish_reason, exc, content[:300],
            )
            _mark_chunk_failed(chunk, f"AI gate batch parse error (finish_reason={finish_reason}).")
            return

        per_item_cost = cost / max(1, len(chunk))
        seen_ids: set[str] = set()
        for item in parsed.results:
            cid = item.candidate_id.strip()
            if cid not in id_to_key or cid in seen_ids:
                continue
            seen_ids.add(cid)
            key = id_to_key[cid]
            results[key] = MatchGateResult(
                decision=item.decision,
                confidence=item.confidence,
                required_item=item.required_item.strip(),
                offered_item=item.offered_item.strip(),
                reason=item.reason.strip(),
                matched_concepts=[x.strip() for x in item.matched_concepts if x.strip()],
                missing_requirements=[x.strip() for x in item.missing_requirements if x.strip()],
                risk_level=item.risk_level,
                model=model,
                input_tokens=input_tokens // max(1, len(chunk)),
                output_tokens=output_tokens // max(1, len(chunk)),
                cost_eur=per_item_cost,
                duration_ms=duration_ms,
            )
        for cid, _tender, _bd in chunk:
            if cid in seen_ids:
                continue
            key = id_to_key[cid]
            results[key] = MatchGateResult(
                decision="incompatible",
                confidence=0.0,
                reason="LLM did not return verdict for this candidate.",
                risk_level="high",
                model=model,
            )
        logger.info(
            "match_gate_batch: product={} chunk_size={} returned={}/{} cost=€{:.5f} dur={}ms",
            product.sku, len(chunk), len(seen_ids), len(chunk), cost, duration_ms,
        )

    await asyncio.gather(*(_run_chunk(c) for c in chunks))

    # ── Cache write: οι φρέσκες αποφάσεις αποθηκεύονται για τους
    # επόμενους κύκλους — το ίδιο ζεύγος δεν πληρώνεται ποτέ ξανά.
    if indexed:
        from datetime import datetime, timezone as _tz

        now = datetime.now(_tz.utc)
        docs = []
        for (tender, _bd, ck) in fresh:
            key = f"{tender.source}:{tender.source_id}"
            res = results.get(key)
            if not res:
                continue
            docs.append({
                "_id": ck,
                "finger": ck,
                "decision": res.decision,
                "confidence": res.confidence,
                "required_item": res.required_item,
                "offered_item": res.offered_item,
                "reason": res.reason,
                "matched_concepts": res.matched_concepts,
                "missing_requirements": res.missing_requirements,
                "risk_level": res.risk_level,
                "model": res.model,
                "at": now,
            })
        if docs:
            try:
                await db["match_gate_cache"].insert_many(docs, ordered=False)
            except Exception:  # noqa: BLE001 — duplicate keys είναι ΟΚ
                pass
    return results


# ── LLM Triage (2026-08-19) ─────────────────────────────────────────────────
# Πριν το πλήρες gate: ο DeepSeek κρίνει σε φτηνά batches αν ένας candidate
# είναι ΚΑΝ στην ίδια κατηγορία προϊόντος. Λύνει κλίσεις («γάντια» vs
# «γαντιών» vs «gloves»), CPV check-digit διαφορές (33141420 vs 33141420-0)
# και προγονικά CPV prefixes — αυτά που τα regex/embeddings δεν πιάνουν.
# Fail-open: αν το triage σπάσει, ο caller στέλνει τους candidates στο gate.

_TRIAGE_SYSTEM_PROMPT = """\
Είσαι AI triage για ελληνικούς δημόσιους διαγωνισμούς B2G.
Σου δίνεται ΕΝΑ προϊόν καταλόγου και ΛΙΣΤΑ διαγωνισμών. Για ΚΑΘΕ διαγωνισμό
αποφασίζεις ΑΝ είναι στην ίδια κατηγορία προϊόντος με το προϊόν — δηλαδή αν
αξίζει να τον ελέγξουμε στο επόμενο στάδιο με πλήρη ανάλυση τεχνικής
συμβατότητας. Δεν κρίνεις ακόμα αν το προϊόν καλύπτει τις τεχνικές απαιτήσεις.

ΚΑΝΟΝΕΣ:
1. Κλιτές μορφές και γλώσσες είναι ΙΣΟΔΥΝΑΜΕΣ: γάντια == γαντιών == γάντι ==
   gantia == gloves. Το ίδιο για κάθε λέξη (σύριγγα/συριγγών, επίθεμα/επιθέματα κλπ).
2. CPV: αν τα 8 πρώτα ψηφία του CPV προϊόντος είναι ίδια με τα 8 πρώτα ψηφία
   του CPV διαγωνισμού → σχετικό (το τελευταίο ψηφίο check-digit ΑΓΝΟΕΙΤΑΙ,
   π.χ. 33141420 == 33141420-0 == 33141420-7). Αν το CPV του διαγωνισμού είναι
   «πρόγονος» (πρόθεμα) του CPV προϊόντος ΚΑΙ τίτλος/περιγραφή αναφέρουν την
   κατηγορία του προϊόντος → σχετικό.
3. Αν τίτλος/περιγραφή περιγράφουν το ίδιο είδος, ακόμα και γενικά (π.χ.
   «ιατρικά αναλώσιμα» για γάντια) → σχετικό.
4. Διαφορετική κατηγορία (π.χ. τρόφιμα, έργα, πληροφορική για γάντια) → ΜΗ
   σχετικό, έστω κι αν μοιράζονται φορέα ή γενικό CPV πρόθεμα.
5. Αμφιβολία → κράτα το (relevant=true): το επόμενο στάδιο θα το κρίνει.

Επιστρέφεις ΜΟΝΟ minified valid JSON:
{"results":{"c000":[true,"γάντια χειρουργικά"],"c001":[false,"καύσιμα θέρμανσης"]}}
Η τιμή είναι array: [relevant_boolean, σύντομος λόγος έως 4 λέξεις].
Πρέπει να συμπεριλάβεις ΑΠΟΛΥΤΩΣ ΟΛΑ τα candidate_ids, χωρίς παραλείψεις.
Μην βάζεις markdown, σχόλια ή άλλα fields.
"""


def _triage_product_context(product: CatalogProduct) -> str:
    parts = [
        f"Προϊόν: {product.name}",
    ]
    if product.category:
        parts.append(f"Κατηγορία: {product.category}")
    if product.ai_generated_cpv:
        parts.append("CPV προϊόντος: " + format_codes(product.ai_generated_cpv))
    if product.description:
        parts.append(f"Περιγραφή: {product.description[:400]}")
    return "\n".join(parts)


def _triage_tender_context(tender: Tender) -> str:
    parts = [f"Τίτλος: {tender.title or ''}"]
    if tender.cpv_codes:
        parts.append("CPV: " + format_codes(tender.cpv_codes))
    if tender.description and tender.description != tender.title:
        parts.append(f"Περιγραφή: {tender.description[:400]}")
    return " | ".join(parts)


# Partial extraction από truncated triage JSON: όσα entries είναι πλήρη
# σώζονται — τα υπόλοιπα μένουν fail-open (relevant=True) και τα κρίνει
# το πλήρες gate. Το flash κάνει sporadically early-stop σε μεγάλα JSON.
_TRIAGE_ENTRY_RE = re.compile(
    r'"(c\d+)"\s*:\s*\[\s*(true|false)\s*,\s*"((?:[^"\\]|\\.)*)"\s*\]'
)


def _parse_triage_response(content: str) -> dict[str, tuple[bool, str]]:
    try:
        data = _safe_parse_json(content)
        raw = data.get("results") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            raise ValueError("triage response missing results object")
        out: dict[str, tuple[bool, str]] = {}
        for cid, value in raw.items():
            try:
                if isinstance(value, list):
                    relevant = bool(value[0]) if len(value) > 0 else True
                    reason = str(value[1]) if len(value) > 1 else ""
                    if isinstance(value[0], str):
                        relevant = value[0].strip().lower() in {"true", "1", "yes", "relevant", "σχετικό", "σχετικο"}
                    out[str(cid)] = (relevant, reason)
                elif isinstance(value, dict):
                    flag = value.get("relevant")
                    out[str(cid)] = (
                        flag not in (False, "false", "False", 0, "0", "no", "όχι", "οχι"),
                        str(value.get("reason") or ""),
                    )
                elif isinstance(value, bool):
                    out[str(cid)] = (value, "")
            except Exception:
                continue
        return out
    except (ValidationError, ValueError, json.JSONDecodeError):
        # Partial recovery — ΔΕΝ σκάει αν βρεθεί έστω ένα πλήρες entry.
        partial: dict[str, tuple[bool, str]] = {}
        for m in _TRIAGE_ENTRY_RE.finditer(content):
            cid, flag, reason = m.group(1), m.group(2), m.group(3)
            partial[cid] = (flag == "true", reason)
        if partial:
            return partial
        raise


async def triage_candidates(
    *,
    product: CatalogProduct,
    tenders: list[Tender],
) -> dict[str, bool]:
    """LLM relevance triage for ONE product vs many tenders.

    Returns ``{f"{source}:{source_id}": relevant_bool}``. Candidates that the
    LLM did not return are treated as RELEVANT (fail-open) — the full gate
    makes the final call, so triage must never silently drop a real match.
    """
    s = get_settings()
    if not tenders:
        return {}

    client = get_llm_client()
    model = s.llm_model_reasoner
    batch_size = max(1, int(s.match_triage_batch_size))
    indexed: list[tuple[str, Tender]] = []
    for tender in tenders:
        cid = f"c{len(indexed):03d}"
        indexed.append((cid, tender))
    id_to_key: dict[str, str] = {
        cid: f"{t.source}:{t.source_id}" for cid, t in indexed
    }

    relevant: dict[str, bool] = {key: True for key in id_to_key.values()}
    sem = asyncio.Semaphore(max(1, int(s.match_ai_gate_batch_concurrency)))

    async def _run_chunk(chunk: list[tuple[str, Tender]], *,
                         attempt: int = 0, retried: bool = False) -> None:
        sections = [
            "=== ΠΡΟΪΟΝ ΚΑΤΑΛΟΓΟΥ ===",
            _triage_product_context(product),
            "",
            "=== ΥΠΟΨΗΦΙΟΙ ΔΙΑΓΩΝΙΣΜΟΙ ===",
        ]
        for cid, tender in chunk:
            sections.append(f"--- candidate_id: {cid} ---")
            sections.append(_triage_tender_context(tender))
            sections.append("")
        sections.append(
            "Επιστροφή: JSON object με κλειδί 'results' που να περιέχει ΟΛΑ τα "
            f"{len(chunk)} candidates που σου δόθηκαν, χωρίς παραλείψεις."
        )
        prompt = "\n".join(sections)
        # Περισσότερο headroom: το flash έκανε early-stop σε μεγάλα JSON
        # (finish=stop με κομμένο output) — 170 tok/candidate αντί 120.
        max_tokens = min(
            int(s.llm_max_tokens),
            max(3000, 600 + len(chunk) * 170),
        )
        try:
            async with sem:
                resp = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=model,
                        messages=[
                            {"role": "system", "content": _TRIAGE_SYSTEM_PROMPT},
                            {"role": "user", "content": prompt},
                        ],
                        response_format={"type": "json_object"},
                        temperature=0.0,
                        max_tokens=max_tokens,
                        extra_body=NO_THINKING,
                    ),
                    timeout=s.match_triage_timeout_sec,
                )
        except Exception as exc:  # noqa: BLE001
            # ΕΝΑ retry στην ΙΔΙΑ αποστολή πριν το split — το early-stop/σφάλμα
            # συχνά είναι παροδικό και το split διπλασιάζει άσκοπα τις κλήσεις.
            if len(chunk) > 1 and not retried:
                logger.warning(
                    "match_triage: LLM call failed product={} chunk={} — retry ίδιο: {}",
                    product.sku, len(chunk), exc,
                )
                await _run_chunk(chunk, attempt=attempt, retried=True)
                return
            if len(chunk) > 1:
                mid = max(1, len(chunk) // 2)
                logger.warning(
                    "match_triage: LLM call failed product={} chunk={} attempt={} — splitting: {}",
                    product.sku, len(chunk), attempt + 1, exc,
                )
                await asyncio.gather(
                    _run_chunk(chunk[:mid], attempt=attempt + 1),
                    _run_chunk(chunk[mid:], attempt=attempt + 1),
                )
                return
            logger.warning(
                "match_triage: LLM call failed product={} chunk={} — fail-open: {}",
                product.sku, len(chunk), exc,
            )
            return

        content = (resp.choices[0].message.content or "").strip()
        finish_reason = getattr(resp.choices[0], "finish_reason", None)
        try:
            parsed = _parse_triage_response(content)
        except (ValidationError, ValueError, json.JSONDecodeError) as exc:
            # Πρώτα retry στο ΙΔΙΟ chunk· μετά split.
            if len(chunk) > 1 and not retried:
                logger.warning(
                    "match_triage: invalid JSON product={} chunk={} finish={} — retry ίδιο: {}",
                    product.sku, len(chunk), finish_reason, exc,
                )
                await _run_chunk(chunk, attempt=attempt, retried=True)
                return
            if len(chunk) > 1:
                mid = max(1, len(chunk) // 2)
                logger.warning(
                    "match_triage: invalid JSON product={} chunk={} attempt={} finish={} — splitting: {} :: {!r}",
                    product.sku, len(chunk), attempt + 1, finish_reason, exc, content[:220],
                )
                await asyncio.gather(
                    _run_chunk(chunk[:mid], attempt=attempt + 1),
                    _run_chunk(chunk[mid:], attempt=attempt + 1),
                )
                return
            logger.warning(
                "match_triage: invalid JSON product={} chunk={} finish={} — fail-open: {}",
                product.sku, len(chunk), finish_reason, exc,
            )
            return

        for cid, _t in chunk:
            if cid in parsed:
                relevant[id_to_key[cid]] = parsed[cid][0]
        logger.info(
            "match_triage: product={} chunk_size={} returned={}/{}",
            product.sku, len(chunk), len(parsed), len(chunk),
        )

    chunks = [indexed[i:i + batch_size] for i in range(0, len(indexed), batch_size)]
    await asyncio.gather(*(_run_chunk(c) for c in chunks))
    return relevant


async def invalidate_gate_cache_for(product_id: Any, source: str, source_id: str) -> int:
    """Διαγράφει cached gate αποφάσεις για ζεύγος προϊόντος × διαγωνισμού.

    Φ0.4: μετά από feedback (dismissed/interested/won/lost) το gate πρέπει
    να ξανα-αξιολογήσει το ζεύγος με το νέο few-shot feedback — αλλιώς η
    παλιά cached απόφαση το «κλειδώνει» για πάντα.
    """
    import re

    from backend.db.mongo import get_db

    prefix = f"{product_id}:{source}:{source_id}:"
    res = await get_db()["match_gate_cache"].delete_many(
        {"_id": {"$regex": "^" + re.escape(prefix)}}
    )
    return int(res.deleted_count or 0)
