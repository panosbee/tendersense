"""Generate Greek + English synonyms and search keywords for a product.

Batched: send N products per LLM call to keep costs low.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import orjson
from loguru import logger

from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.models.catalog import ProductDraft
from backend.models.ingestion import LLMCall

BATCH_SIZE = 4          # smaller batches → more reliable responses
MAX_RETRIES = 1
PER_CALL_TIMEOUT_SEC = 45.0
CONCURRENCY = 2

SYSTEM_PROMPT = (
    "Είσαι ειδικός στη γλώσσα των ελληνικών διακηρύξεων δημοσίων συμβάσεων "
    "(ν. 4412/2016). Παράγεις ΣΥΝΤΟΜΟΥΣ όρους αναζήτησης όπως θα εμφανίζονταν "
    "σε τεχνικές προδιαγραφές και αιτήματα διαγωνισμών. "
    "ΑΠΑΓΟΡΕΥΕΤΑΙ ΑΥΣΤΗΡΑ: επωνυμίες κατασκευαστών/brand (οι διακηρύξεις δεν "
    "τις αναφέρουν ποτέ), ονόματα κατηγοριών, ολόκληρες προτάσεις, "
    "παραφράσεις του εμπορικού ονόματος. Κάθε όρος 3-8 λέξεις. "
    "Αυστηρά JSON, χωρίς markdown."
)

USER_TEMPLATE = """\
Για κάθε προϊόν παρακάτω δώσε συμπαγές JSON:
- synonyms: 5-8 ΣΥΝΤΟΜΟΙ όροι όπως θα εμφανίζονταν σε ελληνική διακήρυξη
  (π.χ. «γάντια χειρουργικά», «ΓΑΝΤΙΑ ΧΕΙΡΟΥΡΓΕΙΟΥ», «γάντια άνευ πούδρας»,
  «χειρουργικά γάντια μιας χρήσεως», «surgical gloves»).
  Υποχρεωτικά: μία παραλλαγή σε ΚΕΦΑΛΑΙΑ και ένας ΑΓΓΛΙΚΟΣ όρος.
  ΜΗΝ βάλεις: brand/κατασκευαστή, κατηγορία, το ίδιο το εμπορικό όνομα,
  ολόκληρες προτάσεις.
- keywords: 3-5 λέξεις-κλειδιά lowercase (ελληνικά), χωρίς brand.

Επέστρεψε JSON: {{"items": [{{"sku": "...", "synonyms": [...], "keywords": [...]}}]}}.

ΠΡΟΪΟΝΤΑ:
{products_json}
"""


@dataclass
class SynonymResult:
    enriched: list[ProductDraft]
    llm_calls: list[LLMCall]
    total_cost_eur: float


def _safe_parse_json(content: str) -> dict:
    content = content.strip()
    if content.startswith("```"):
        content = content.strip("`")
        if content.lower().startswith("json"):
            content = content[4:].strip()
    try:
        return orjson.loads(content)
    except Exception:
        return json.loads(content)


def _dedupe_terms(terms: list[str], *, limit: int) -> list[str]:
    seen: dict[str, str] = {}
    for term in terms:
        cleaned = " ".join(str(term or "").strip().split())
        key = cleaned.casefold()
        if len(cleaned) >= 3 and key not in seen:
            seen[key] = cleaned
    return list(seen.values())[:limit]


def _base_enrich(draft: ProductDraft) -> None:
    text = " ".join(
        part for part in (
            draft.name,
            draft.category or "",
            draft.manufacturer or "",
            draft.description or "",
            draft.technical_specs or "",
        ) if part
    )
    english_name = ""
    if draft.description:
        first_sentence = re.split(r"[.!;]\s+", draft.description.strip(), maxsplit=1)[0]
        if re.search(r"[A-Za-z]", first_sentence):
            english_name = first_sentence
    acronym_terms = re.findall(r"\b[A-ZΑ-Ω]{2,}[A-ZΑ-Ω0-9-]*\b", text)
    # ΜΟΝΟ ακρωνύμια/τεχνικά — ΟΧΙ brand, ΟΧΙ κατηγορία, ΟΧΙ εμπορικό όνομα
    # (οι διακηρύξεις δεν τα αναφέρουν — τροφοδοτούν θόρυβο στο 20% keyword).
    useful_phrases = [*acronym_terms]
    draft.ai_generated_synonyms = _dedupe_terms(
        [*draft.ai_generated_synonyms, *useful_phrases],
        limit=14,
    )
    keyword_candidates = re.findall(r"[\wΑ-Ωα-ωΆ-ώ]{4,}", text.lower(), flags=re.UNICODE)
    blocked = {"medical", "single", "χρήσης", "σειρά", "with", "και", "για", "των", "στο"}
    draft.ai_generated_keywords = _dedupe_terms(
        [*draft.ai_generated_keywords, *(term for term in keyword_candidates if term not in blocked)],
        limit=10,
    )


def _fold_term(term: str) -> str:
    """Fold για σύγκριση (τόνοι εκτός, πεζά, στίξη εκτός)."""
    import unicodedata

    s = unicodedata.normalize("NFKC", term or "")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    s = s.casefold()
    return re.sub(r"[\s.\-()/,&'\"«»]+", "", s)


def _clean_synonyms(draft: ProductDraft) -> None:
    """Post-filter: κόβει brand/κατηγορία/όνομα/μακριές φράσεις από συνώνυμα."""
    blocked_terms = {
        _fold_term(t) for t in (draft.manufacturer, draft.category, draft.name) if t
    }

    def _ok(term: str) -> bool:
        cleaned = " ".join(str(term or "").strip().split())
        if len(cleaned) < 3:
            return False
        if len(cleaned.split()) > 8:
            return False
        folded = _fold_term(cleaned)
        if not folded:
            return False
        for blocked in blocked_terms:
            if blocked and (folded == blocked or (len(blocked) >= 6 and blocked in folded)):
                return False
        return True

    cleaned = [t for t in draft.ai_generated_synonyms if _ok(t)]
    draft.ai_generated_synonyms = list(dict.fromkeys(cleaned))[:10]


async def generate_synonyms(
    drafts: list[ProductDraft],
    *,
    model: str,
) -> SynonymResult:
    if not drafts:
        return SynonymResult(enriched=[], llm_calls=[], total_cost_eur=0.0)

    for draft in drafts:
        _base_enrich(draft)

    client = get_llm_client()
    calls: list[LLMCall] = []
    total_cost = 0.0
    by_sku = {d.sku: d for d in drafts}
    sem = asyncio.Semaphore(CONCURRENCY)

    async def _process_batch(batch: list[ProductDraft]) -> list[LLMCall]:
        """Process one batch with retry + hard timeout."""
        compact = [
            {
                "sku": d.sku,
                "name": d.name,
                "category": d.category,
                "manufacturer": d.manufacturer,
                "description": (d.description or "")[:280],
            }
            for d in batch
        ]
        prompt = USER_TEMPLATE.format(products_json=json.dumps(compact, ensure_ascii=False))
        batch_calls: list[LLMCall] = []

        for attempt in range(1, MAX_RETRIES + 1):
            t0 = time.perf_counter()
            try:
                resp = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=model,
                        messages=[
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": prompt},
                        ],
                        response_format={"type": "json_object"},
                        temperature=0.3,
                        max_tokens=4096,
                        extra_body=NO_THINKING,
                    ),
                    timeout=PER_CALL_TIMEOUT_SEC,
                )
            except asyncio.TimeoutError:
                logger.warning("Synonym batch hard-timeout {}s (attempt {})", PER_CALL_TIMEOUT_SEC, attempt)
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(2.0 * attempt)
                continue
            except Exception as e:
                logger.error("Synonym LLM call failed (attempt {}): {}", attempt, e)
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(2.0 * attempt)
                continue

            dur_ms = int((time.perf_counter() - t0) * 1000)
            usage = resp.usage
            in_tok = getattr(usage, "prompt_tokens", 0) or 0
            out_tok = getattr(usage, "completion_tokens", 0) or 0
            cost = estimate_cost_eur(model, in_tok, out_tok)
            batch_calls.append(LLMCall(
                model=model, input_tokens=in_tok, output_tokens=out_tok,
                cost_eur=cost, purpose="ingestion_synonyms",
                timestamp=datetime.now(timezone.utc), duration_ms=dur_ms,
            ))

            raw_content = resp.choices[0].message.content
            reasoning = getattr(resp.choices[0].message, "reasoning_content", None)
            finish = resp.choices[0].finish_reason
            content = (raw_content or "").strip()
            if not content:
                logger.warning(
                    "Synonym batch empty content (attempt {}) | finish={} | reasoning_len={} | raw={!r}",
                    attempt, finish,
                    len(reasoning) if reasoning else 0,
                    raw_content,
                )
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(1.0)
                continue

            try:
                payload = _safe_parse_json(content)
            except Exception as e:
                logger.warning("synonym JSON parse failed (attempt {}): {} | content[:200]={}", attempt, e, content[:200])
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(1.0)
                continue

            # Success — συγχώνευση με τα base (ακρωνύμια) και write into by_sku
            matched = 0
            for it in payload.get("items", []):
                sku = str(it.get("sku") or "").strip()
                if sku in by_sku:
                    d = by_sku[sku]
                    d.ai_generated_synonyms = _dedupe_terms(
                        [
                            *(d.ai_generated_synonyms or []),
                            *[str(s).strip() for s in (it.get("synonyms") or []) if s],
                        ],
                        limit=14,
                    )
                    d.ai_generated_keywords = _dedupe_terms(
                        [
                            *(d.ai_generated_keywords or []),
                            *[str(s).strip().lower() for s in (it.get("keywords") or []) if s],
                        ],
                        limit=10,
                    )
                    matched += 1
            logger.info("Synonym batch done — {} products enriched", matched)
            return batch_calls

        logger.warning("Synonym batch exhausted {} retries — skipping", MAX_RETRIES)
        return batch_calls

    # Run batches with bounded concurrency
    batches = [drafts[i:i + BATCH_SIZE] for i in range(0, len(drafts), BATCH_SIZE)]
    async def _bounded(batch):
        async with sem:
            return await _process_batch(batch)

    results = await asyncio.gather(*[_bounded(b) for b in batches], return_exceptions=True)
    for r in results:
        if isinstance(r, list):
            for c in r:
                total_cost += c.cost_eur
                calls.append(c)
        elif isinstance(r, Exception):
            logger.error("Synonym batch raised: {}", r)

    # Post-filter: ποτέ brand/κατηγορία/εμπορικό όνομα, ποτέ >8 λέξεις
    for draft in drafts:
        _clean_synonyms(draft)

    return SynonymResult(enriched=list(by_sku.values()), llm_calls=calls, total_cost_eur=total_cost)
