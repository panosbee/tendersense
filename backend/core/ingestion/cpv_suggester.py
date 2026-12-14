"""Suggest CPV codes per product using hybrid search over the CPV taxonomy.

Stages:
  1. Domain/lexical candidates from Mongo plus semantic candidates from Chroma.
  2. Jina rerank to reorder the shortlist with multilingual cross-encoder relevance.
  3. Optional LLM re-rank to pick the best 1-3 (cheap, batched).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import orjson
from loguru import logger

from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.core.embeddings.embedder import embed_texts
from backend.core.jina.client import rerank
from backend.db.chroma import CPV_COLLECTION, get_collection
from backend.db.mongo import get_db
from backend.models.catalog import ProductDraft
from backend.models.ingestion import LLMCall

SHORTLIST_SIZE = 30
SEMANTIC_SHORTLIST_SIZE = 32
MONGO_LEXICAL_LIMIT = 60
BATCH = 4
PER_CALL_TIMEOUT_SEC = 150.0
MAX_RETRIES = 3

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

# If ANY of these tokens appear in the product query, the product is medical.
# Semantic candidates (33xxx) are boosted to the front of the shortlist before
# Jina rerank so the LLM always sees relevant options.
_MEDICAL_TRIGGERS: tuple[str, ...] = (
    # Greek
    "χειρουργ", "ιατρ", "νοσοκ", "ενδοσκ", "καθετ", "αισθητηρ", "αισθητήρ",
    "αναισθ", "αποστειρ", "αποστείρ", "οφθαλμ", "καρδ", "αγγειοχ",
    "γαστροσκ", "κολονοσκ", "βρογχοσκ", "λαπαροσκ", "ορθοπ", "νευροχ",
    "αναστομ", "κοπτορραπτ", "κοπτορράπτ", "ραμμα", "ράμμα",
    "διαστολ", "σφιγκτ", "επιδεσμ", "γαντι", "γάντι",
    "πεδιο χειρ", "χειρουργικ", "αποστειρωτ", "ασθεν",
    "σπιρομετρ", "οξυμετρ", "παλμικ", "σφυγμ",
    "ρινογαστρ", "ρινονηστ", "σιτισ", "εντερ",
    "βιοψ", "λαβιδ", "αγκιστρ", "νυστερ", "νυστέρ",
    "αναλωσιμ", "αναλώσιμ",
    "αντισηπτ", "χλωρεξιδιν", "γαζα", "γαζο", "ορο", "εγχυση", "εγχύση",
    # English
    "surgical", "ophthalm", "endoscop", "catheter",
    "anaesth", "anesthes", "sterili", "disposable", "glove", "drape",
    "stapl", "sutur", "dilat", "forcep", "biopsy", "medical", "clinical",
    "feeding tube", "nasogastr", "nasojejun", "enteral",
    # Brand/category markers that always mean medical
    "alcon", "olympus", "boston scientific", "ethicon", "medtronic",
    "covidien", "philips intellivue", "ge healthcare", "molnlycke",
    "mölnlycke", "ansell", "beaver-visitec", "pentax medical",
)


# Word-start matching: τα triggers ΕΙΝΑΙ stems («χειρουργ», «ιατρ», «καθετ»,
# «ραμμα») οπότε αρκεί να πιάνουν ΑΡΧΗ λέξης — όχι οπουδήποτε μέσα σε λέξη.
# Ιστορικό bug: το «προγράμματα» περιέχει «ράμμα» (ράμμα χειρουργικής ραφής)
# → λάθος medical guardrail {33,38} → πετιόνταν ΟΛΑ τα σωστά candidates
# (π.χ. δορυφορικές υπηρεσίες 64214100/32531000/35631100) και ο suggester
# γύριζε κενό ή άσχετα ιατρικά.
_MEDICAL_START_RE = re.compile(
    "|".join(rf"(?<!\w){re.escape(trigger)}" for trigger in _MEDICAL_TRIGGERS),
    re.IGNORECASE,
)


def _is_medical_query(query: str) -> bool:
    """Return True if the product query is clearly medical/surgical."""
    return bool(_MEDICAL_START_RE.search(query.casefold()))


_DOMAIN_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        (
            "cgm",
            "dexcom",
            "freestyle",
            "libre",
            "glucose",
            "diabetes",
            "diabetic",
            "insulin",
            "glycemic",
            "glycaemic",
            "γλυκοζ",
            "γλυκόζ",
            "σακχ",
            "διαβη",
            "ινσουλ",
        ),
        (
            "33124000",
            "33124100",
            "33124130",
            "33195000",
            "33195100",
            "33100000",
            "33141000",
            "33141300",
            "33141900",
            "33696200",
            "38434520",
        ),
    ),
    (
        ("diagnostic", "diagnostics", "διαγνω"),
        ("33124000", "33124100", "33124110", "33124130", "33141625"),
    ),
    (
        ("patient-monitor", "patient monitoring", "παρακολούθηση ασθεν", "παρακολουθηση ασθεν"),
        ("33195000", "33195100", "33195110", "33195200"),
    ),
)

# ── Guardrail: προϊόντα Τεχνολογίας Πληροφορικής ΕΠΙΤΡΕΠΟΝΤΑΙ ΜΟΝΟ ICT roots.
# Χωρίς αυτό, ο lexical matcher έφερνε «33180000 — συσκευές υποστήριξης»
# για «υπηρεσίες υποστήριξης λογισμικού» και το LLM διάλεγε ιατρικά.
_ICT_TRIGGERS: tuple[str, ...] = (
    "λογισμικ", "πληροφορικ", "software", "υπολογιστ", "computer",
    "δικτυ", "network", "διαδικτυ", "internet", "κυβερνο", "cyber",
    "διακομιστ", "server", "τηλεπικοινωνι", "telecommunication",
    "ψηφιακ", "digital", "it ", " e-government", "ηλεκτρονικ", "electronic",
)
_ICT_ROOTS = frozenset({"30", "31", "32", "48", "64", "71", "72", "79"})


def _is_ict_query(query: str) -> bool:
    q = query.casefold()
    return any(t in q for t in _ICT_TRIGGERS)


def _guardrail_roots(query: str) -> frozenset | None:
    """Επιστρέφει τα ΕΠΙΤΡΕΠΤΑ 2ψήφια CPV roots για το προϊόν — ή None
    (τίμια αποχή — άγνωστο domain, κανένα στενό φίλτρο).

    ICT → ICT roots· ιατρικά → 33/38· οικοδομικά/ενέργεια/τρόφιμα/γραφική
    ύλη → τα guard_roots των domain lexicons. Έτσι ΚΑΘΕ domain
    προστατεύεται από άσχετους κωδικούς (όχι μόνο το ICT).
    """
    q = query.casefold()
    if _is_ict_query(query):
        return _ICT_ROOTS
    if _is_medical_query(query):
        return frozenset({"33", "38"})
    from backend.core.ai.domain_lexicons import DOMAIN_LEXICONS, _fold

    folded = _fold(query)
    for name, lex in DOMAIN_LEXICONS.items():
        if name == "medical":
            continue
        for kw in lex["keywords"]:
            if _fold(kw) in folded:
                return frozenset(lex["guard_roots"])
    return None

SYSTEM = (
    "Είσαι ειδικός στους κωδικούς CPV (Common Procurement Vocabulary) για δημόσιες "
    "προμήθειες, κατασκευές και υπηρεσίες. Για κάθε προϊόν/υπηρεσία επιλέγεις "
    "τους 1-3 πιο κατάλληλους CPV αποκλειστικά από τη λίστα υποψηφίων. "
    "ΚΑΝΟΝΕΣ: "
    "(1) Η κατηγορία προκύπτει από την περιγραφή του προϊόντος/υπηρεσίας, όχι από "
    "προεπιλεγμένο κλάδο. Χρησιμοποίησε την επίσημη CPV ταξινομία για αγαθά, έργα "
    "ή υπηρεσίες. "
    "(2) Μην επιλέγεις CPV από άσχετη οικογένεια. Αν κανένας υποψήφιος δεν ταιριάζει "
    "ακριβώς, διάλεξε τον πλησιέστερο λειτουργικά και άφησε κενό αν δεν υπάρχει "
    "λογική επιλογή. "
    "(3) Επιστρέφεις ΜΟΝΟ κωδικούς που υπάρχουν στους υποψηφίους. Αυστηρά JSON."
)

USER = """\
Για κάθε προϊόν/υπηρεσία διάλεξε 1-3 CPV codes ΜΟΝΟ από τους υποψηφίους.
Η επιλογή πρέπει να βασίζεται στην πραγματική φύση του αντικειμένου (αγαθό, έργο ή υπηρεσία),
ανεξάρτητα από κλάδο.

ΠΡΟΪΟΝΤΑ ΚΑΙ ΥΠΟΨΗΦΙΟΙ:
{payload}

Επέστρεψε: {{"items": [{{"sku": "...", "cpv": ["33141420"]}}]}}.
"""


@dataclass
class CPVResult:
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


def _cpv_description(row: dict[str, Any]) -> str:
    return (
        f"[{row.get('code')}] "
        f"{(row.get('description_el') or '').strip()} | "
        f"{(row.get('description_en') or '').strip()}"
    )


def _add_candidate(
    candidates: list[dict],
    seen_codes: set[str],
    *,
    code: str,
    description: str,
    source: str,
) -> None:
    clean_code = str(code or "").strip()
    if not clean_code or clean_code in seen_codes:
        return
    seen_codes.add(clean_code)
    candidates.append({"code": clean_code, "description": description, "source": source})


def _domain_codes_for_query(query: str) -> list[str]:
    normalized = query.casefold()
    codes: list[str] = []
    seen_codes: set[str] = set()
    for triggers, rule_codes in _DOMAIN_RULES:
        if any(trigger in normalized for trigger in triggers):
            for code in rule_codes:
                if code not in seen_codes:
                    seen_codes.add(code)
                    codes.append(code)
    return codes


def _query_terms(query: str) -> list[str]:
    seen_terms: set[str] = set()
    terms: list[str] = []
    for token in _TOKEN_RE.findall(query.casefold()):
        if len(token) < 4 or token in seen_terms:
            continue
        if token.isdigit() and len(token) < 6:
            continue
        seen_terms.add(token)
        terms.append(token)
        if len(terms) >= 14:
            break
    return terms


async def _mongo_shortlist_for_query(query: str) -> list[dict]:
    db = get_db()
    candidates: list[dict] = []
    seen_codes: set[str] = set()

    domain_codes = _domain_codes_for_query(query)
    if domain_codes:
        async for row in db.cpv_codes.find({"code": {"$in": domain_codes}}):
            _add_candidate(
                candidates,
                seen_codes,
                code=row.get("code"),
                description=_cpv_description(row),
                source="domain",
            )

    terms = _query_terms(query)
    if not terms:
        return candidates

    text_or: list[dict[str, Any]] = []
    for term in terms:
        patterns = [term]
        # Κλιτές μορφές: «ηλεκτρόδιο» → «ηλεκτρόδι» πιάνει και «Ηλεκτρόδια».
        if len(term) >= 6:
            patterns.append(term[:-2])
        for pattern in patterns:
            text_or.append({"description_el": {"$regex": re.escape(pattern), "$options": "i"}})
            text_or.append({"description_en": {"$regex": re.escape(pattern), "$options": "i"}})
            if term.isdigit():
                text_or.append({"code": {"$regex": re.escape(pattern), "$options": "i"}})

    async for row in db.cpv_codes.find({"$or": text_or}).limit(MONGO_LEXICAL_LIMIT):
        _add_candidate(
            candidates,
            seen_codes,
            code=row.get("code"),
            description=_cpv_description(row),
            source="lexical",
        )
    return candidates


def _semantic_shortlist_for_query(query: str, k: int = SEMANTIC_SHORTLIST_SIZE) -> list[dict]:
    coll = get_collection(CPV_COLLECTION)
    if coll.count() == 0:
        return []
    emb = embed_texts([query], query=True)
    try:
        res = coll.query(query_embeddings=[emb[0]], n_results=k)
    except Exception as e:
        logger.warning("CPV query failed: {}", e)
        return []
    out: list[dict] = []
    ids = res.get("ids", [[]])[0]
    metas = res.get("metadatas", [[]])[0]
    docs = res.get("documents", [[]])[0]
    for cid, meta, doc in zip(ids, metas, docs):
        out.append({
            "code": (meta or {}).get("code", cid),
            "description": doc,
            "source": "semantic",
        })
    return out


def _local_rerank(query: str, candidates: list[dict], k: int) -> list[dict]:
    """Τοπικό semantic rerank με το local embedding μοντέλο (E5).

    Αντικαθιστά το Jina rerank όταν αυτό είναι disabled/χωρίς balance —
    αλλιώς η shortlist έπεφτε σε lexical σκουπίδια (π.χ. «δέρματος» →
    «Δέρματα» leather) και ο LLM δεν έβρισκε τίποτα σχετικό.
    """
    try:
        import math

        from backend.core.embeddings.embedder import embed_texts

        q = embed_texts([query], query=True)[0]
        docs = [str(c.get("description") or "") for c in candidates]
        embs = embed_texts(docs)

        def _cos(a: list[float], b: list[float]) -> float:
            dot = sum(x * y for x, y in zip(a, b))
            na = math.sqrt(sum(x * x for x in a))
            nb = math.sqrt(sum(y * y for y in b))
            return dot / (na * nb + 1e-9)

        scored = sorted(zip(candidates, embs), key=lambda ce: -_cos(q, ce[1]))
        reordered = []
        for c, _emb in scored[:k]:
            c = dict(c)
            c["rerank_score"] = None
            reordered.append(c)
        return reordered
    except Exception:
        return candidates[:k]


def _jina_rerank_shortlist(query: str, candidates: list[dict], k: int) -> list[dict]:
    if len(candidates) <= 1:
        return candidates[:k]
    try:
        ranked = rerank(
            query=query,
            documents=[str(candidate.get("description") or "") for candidate in candidates],
            top_n=min(k, len(candidates)),
        )
    except Exception as exc:
        logger.warning("CPV Jina rerank failed — falling back to local semantic rerank: {}", exc)
        return _local_rerank(query, candidates, k)

    if not ranked:
        return candidates[:k]

    reordered: list[dict] = []
    used_indexes: set[int] = set()
    for result in ranked:
        if result.index < 0 or result.index >= len(candidates) or result.index in used_indexes:
            continue
        candidate = dict(candidates[result.index])
        candidate["rerank_score"] = round(result.relevance_score, 6)
        reordered.append(candidate)
        used_indexes.add(result.index)

    for index, candidate in enumerate(candidates):
        if index not in used_indexes:
            reordered.append(candidate)
    return reordered[:k]


async def _shortlist_for_query(
    query: str,
    k: int = SHORTLIST_SIZE,
    *,
    use_jina_rerank: bool = True,
) -> list[dict]:
    candidates: list[dict] = []
    seen_codes: set[str] = set()

    mongo_candidates = await _mongo_shortlist_for_query(query)
    semantic_candidates = _semantic_shortlist_for_query(query)

    medical = _is_medical_query(query)

    # ΤΑΞΗ: semantic ΠΡΩΤΑ για ΟΛΟΥΣ — το vector store του CPV taxonomy
    # είναι η αξιόπιστη πηγή· το mongo lexical φέρνει σκουπίδια από
    # περιγραφές που τυχαίνει να περιέχουν μία λέξη του προϊόντος
    # (π.χ. «υποστήριξη» → «συσκευές υποστήριξης» 33180000).
    for candidate in semantic_candidates:
        _add_candidate(
            candidates, seen_codes,
            code=candidate.get("code"),
            description=candidate.get("description") or "",
            source=candidate.get("source") or "semantic",
        )
    for candidate in mongo_candidates:
        _add_candidate(
            candidates, seen_codes,
            code=candidate.get("code"),
            description=candidate.get("description") or "",
            source=candidate.get("source") or "mongo",
        )
    if medical:
        # Also ensure 33100000 (Ιατρικές συσκευές) is always present as fallback
        _add_candidate(candidates, seen_codes,
                       code="33100000",
                       description="[33100000] Ιατρικές συσκευές | Medical devices",
                       source="medical_fallback")
        logger.debug("CPV shortlist: medical query detected")

    # GUARDRAIL (ΟΛΑ τα domains): το προϊόν επιτρέπεται ΜΟΝΟ CPV από τα
    # roots του κλάδου του — ιατρικά 33 για λογισμικό, έντυπα 22 για
    # οικοδομικά κτλ. αποκλείονται ντετερμινιστικά, όχι από το LLM.
    allowed_roots = _guardrail_roots(query)
    if allowed_roots:
        filtered = [c for c in candidates if str(c["code"])[:2] in allowed_roots]
        if filtered:
            candidates = filtered

    if not use_jina_rerank:
        return candidates[:k]
    return _jina_rerank_shortlist(query, candidates, k)


def _draft_query_text(draft: ProductDraft) -> str:
    return " ".join(
        part
        for part in (
            draft.name,
            draft.category or "",
            draft.manufacturer or "",
            draft.description,
            draft.technical_specs,
            " ".join(draft.ai_generated_synonyms),
            " ".join(draft.ai_generated_keywords),
        )
        if part
    )


_VALID_CPV_RE = re.compile(r"^\d{8}(?:-\d)?$")


def sanitize_cpv_codes(codes: list[str]) -> list[str]:
    """Κανονικοποίηση σε 8ψήφιους κωδικούς (ΧΩΡΙΣ check digit).

    Ο check digit είναι περιττός — και επικίνδυνος: τα ίδια τα έγγραφα
    τον γράφουν λάθος (π.χ. 33141420-0 αντί 33141420-9). Όλη η σύγκριση
    CPV (matcher, firewall, BI) γίνεται στα 8 ψηφία.
    Ό,τι δεν είναι κωδικός (brand, ονόματα, περιγραφές) απορρίπτεται —
    ποτέ σκουπίδια στο ai_generated_cpv."""
    out: list[str] = []
    for c in codes:
        c = str(c or "").strip()
        if not _VALID_CPV_RE.match(c):
            continue
        digits = "".join(ch for ch in c if ch.isdigit())[:8]
        if digits not in out:
            out.append(digits)
    return out[:3]


def _longest_common_prefix(codes: list[str]) -> str:
    if not codes:
        return ""
    prefix = codes[0]
    for code in codes[1:]:
        while not code.startswith(prefix) and prefix:
            prefix = prefix[:-1]
    return prefix


def _cpv_consensus(codes: list[str]) -> float:
    """Ομοφωνία μεταξύ των προτεινόμενων CPV (ιεραρχική συμφωνία)."""
    if len(codes) <= 1:
        return 0.7
    lcp = _longest_common_prefix(codes)
    if len(lcp) >= 6:
        return 1.0
    if len(lcp) >= 4:
        return 0.7
    if len(lcp) >= 2:
        return 0.4
    return 0.1


def _assign_confidence(draft: ProductDraft) -> None:
    """Υπολογίζει confidence από σήματα (όχι σταθερά):
    0.4·πληρότητα + 0.3·ομοφωνία CPV + 0.3·ποιότητα εξαγωγής."""
    completeness = 0.0
    if draft.name:
        completeness += 0.25
    if draft.description:
        completeness += 0.25
    if draft.category:
        completeness += 0.25
    if draft.price_eur is not None:
        completeness += 0.25
    consensus = _cpv_consensus(draft.ai_generated_cpv or [])
    quality = 0.6 if draft.needs_review else 1.0
    draft.confidence = round(0.4 * completeness + 0.3 * consensus + 0.3 * quality, 2)


async def suggest_cpv(
    drafts: list[ProductDraft],
    *,
    model: str,
    llm_rerank: bool = True,
    use_jina_rerank: bool = True,
) -> CPVResult:
    if not drafts:
        return CPVResult(enriched=[], llm_calls=[], total_cost_eur=0.0)

    coll = get_collection(CPV_COLLECTION)
    if coll.count() == 0:
        logger.warning("CPV taxonomy empty in Chroma — skipping CPV suggestion. "
                       "Run scripts/load_cpv_taxonomy.py first.")
        return CPVResult(enriched=drafts, llm_calls=[], total_cost_eur=0.0)

    # Stage 1: shortlist per product
    shortlists: dict[str, list[dict]] = {}
    for draft in drafts:
        shortlists[draft.sku] = await _shortlist_for_query(
            _draft_query_text(draft),
            use_jina_rerank=use_jina_rerank,
        )

    if not llm_rerank:
        # Take the top hit only
        for d in drafts:
            sl = shortlists.get(d.sku) or []
            if sl:
                d.ai_generated_cpv = sanitize_cpv_codes([sl[0]["code"]])
            _assign_confidence(d)
        return CPVResult(enriched=drafts, llm_calls=[], total_cost_eur=0.0)

    # Stage 2: LLM rerank in batches
    client = get_llm_client()
    calls: list[LLMCall] = []
    total_cost = 0.0
    by_sku = {d.sku: d for d in drafts}

    for start in range(0, len(drafts), BATCH):
        batch = drafts[start : start + BATCH]
        payload_items = []
        for d in batch:
            payload_items.append({
                "sku": d.sku,
                "name": d.name,
                "category": d.category,
                "candidates": shortlists.get(d.sku, []),
            })
        prompt = USER.format(payload=json.dumps(payload_items, ensure_ascii=False))

        batch_ok = False
        for attempt in range(1, MAX_RETRIES + 1):
            t0 = time.perf_counter()
            try:
                resp = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=model,
                        messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                        response_format={"type": "json_object"},
                        temperature=0.0,
                        max_tokens=8192,
                        extra_body=NO_THINKING,
                    ),
                    timeout=PER_CALL_TIMEOUT_SEC,
                )
            except asyncio.TimeoutError:
                logger.warning("CPV rerank timeout {}s (attempt {})", PER_CALL_TIMEOUT_SEC, attempt)
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(2.0 * attempt)
                continue
            except Exception as e:
                logger.error("CPV LLM rerank failed (attempt {}): {}", attempt, e)
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(2.0 * attempt)
                continue
            dur_ms = int((time.perf_counter() - t0) * 1000)

            usage = resp.usage
            in_tok = getattr(usage, "prompt_tokens", 0) or 0
            out_tok = getattr(usage, "completion_tokens", 0) or 0
            cost = estimate_cost_eur(model, in_tok, out_tok)
            total_cost += cost
            calls.append(LLMCall(
                model=model, input_tokens=in_tok, output_tokens=out_tok,
                cost_eur=cost, purpose="ingestion_cpv_rerank",
                timestamp=datetime.now(timezone.utc), duration_ms=dur_ms,
            ))

            content = (resp.choices[0].message.content or "").strip()
            if not content:
                logger.warning("CPV rerank empty content (attempt {})", attempt)
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(1.0)
                continue

            try:
                data = _safe_parse_json(content)
            except Exception as e:
                logger.warning("cpv rerank parse failed (attempt {}): {}", attempt, e)
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(1.0)
                continue

            valid_codes_per_sku = {
                d.sku: {sanitize_cpv_codes([c["code"]])[0] for c in shortlists.get(d.sku, [])
                        if sanitize_cpv_codes([c["code"]])}
                for d in batch
            }
            matched = 0
            for it in data.get("items", []):
                sku = str(it.get("sku") or "")
                cpv_list = sanitize_cpv_codes([str(c).strip() for c in (it.get("cpv") or []) if c])
                allowed = valid_codes_per_sku.get(sku, set())
                cleaned = [c for c in cpv_list if c in allowed][:3]
                if sku in by_sku and cleaned:
                    by_sku[sku].ai_generated_cpv = cleaned
                    matched += 1
            logger.info("CPV batch done — {} products assigned codes", matched)
            batch_ok = True
            break

        if not batch_ok:
            logger.warning("CPV batch at offset {} exhausted retries — skipping", start)

    for d in drafts:
        _assign_confidence(d)

    return CPVResult(enriched=list(by_sku.values()), llm_calls=calls, total_cost_eur=total_cost)
