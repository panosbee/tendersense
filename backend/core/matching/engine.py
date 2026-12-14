"""Hybrid matcher engine (v2 — May 2026).

Final score formula (deterministic after AI gate):

    final = 0.15 * embed + 0.15 * rerank + 0.20 * keyword
          + 0.25 * cpv + 0.25 * calibrated_ai_confidence

Where:
- ``embed``         cosine similarity from the Chroma vector query (0..1)
- ``rerank``        Jina reranker relevance score (0..1)
- ``keyword``       deterministic lexical/product-term overlap (0..1)
- ``cpv``           deterministic CPV prefix overlap (0..1)
- ``ai_confidence`` MatchGate compatibility confidence (0..1), calibrated down
                    when it diverges too far from deterministic signals

AI is an adjudicator, not the only judge. High AI confidence without retrieval,
keyword, or CPV support is treated as low-agreement evidence and cannot dominate
the final score by itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from rapidfuzz import fuzz

from backend.models.catalog import CatalogProduct
from backend.models.match import ScoreBreakdown
from backend.models.tender import Tender
from backend.utils.greek_morph import stem_token
from backend.utils.greek_text import keyword_set, normalize as gnorm

# ── Final-score weights (must sum to 1.0) ──────────────────────────────────
W_EMBED = 0.15
W_RERANK = 0.15
W_KEYWORD = 0.20
W_CPV = 0.25
W_AI_CONF = 0.25
# Φ1.2 — βάρος επικάλυψης ΕΝΝΟΙΩΝ. Εφαρμόζεται ΜΟΝΟ όταν concept > 0:
# τα υπόλοιπα βάρη κλιμακώνονται ×(1−W_CONCEPT), οπότε όταν δεν υπάρχει
# κοινή έννοια η συμπεριφορά είναι ΑΚΡΙΒΩΣ η παλιά (χωρίς τιμωρία).
W_CONCEPT = 0.06

# Renormalized weights when CPV is missing on either side (product/tender):
# το 0.25 του CPV ανακατανέμεται στα υπόλοιπα (δεν τιμωρούμε για δεδομένο
# που δεν φταίει ο πωλητής, ούτε δίνουμε δωρεάν βαθμό).
W_EMBED_NOCPV = 0.20
W_RERANK_NOCPV = 0.20
W_KEYWORD_NOCPV = 0.267
W_AI_CONF_NOCPV = 0.333

# Kept for callers that display/store the normalized embedding signal.
W_SEMANTIC = 0.0

# ── Score thresholds ────────────────────────────────────────────────────────
MIN_FINAL_SCORE = 0.45        # persisted only if final ≥ this
MIN_RETRIEVAL_SCORE = 0.30    # 0.5*embed + 0.5*rerank floor before AI gate
SEMANTIC_FLOOR = 0.20         # cosine floor (used by ``normalize_semantic``)
FUZZY_TOKEN_MATCH = 88        # rapidfuzz partial_ratio threshold (0..100)

GENERIC_KEYWORD_TERMS = {
    "και", "για", "την", "της", "των", "του", "τους", "στις", "στη", "στο", "στα",
    "σε", "με", "απο", "χωρις", "κατα", "ως", "εως", "μια", "μιας", "ενα", "ενος",
    "χρηση", "χρησης", "τυπου", "ενηλικων", "παιδων", "ασθενων", "τεμαχια", "τεμαχιων",
    "προμηθεια", "προμηθειας", "προσφορα", "προσφορας", "προσκληση", "διακηρυξη",
    "υποβολη", "υποβολης", "εκδηλωση", "εκδηλωσης", "ενδιαφερον", "ενδιαφεροντος",
    "υλικο", "υλικου", "υλικων", "ιατρικο", "ιατρικου", "ιατρικων", "υγειονομικο",
    "υγειονομικου", "υγειονομικων", "νοσοκομειο", "νοσοκομειου", "τμημα", "τμηματος",
    "health", "care", "healthcare", "medical", "technology", "technologies", "surgical",
}


def _is_specific_keyword_term(term: str) -> bool:
    normalized = gnorm(term).strip()
    if len(normalized) < 3 or normalized in GENERIC_KEYWORD_TERMS:
        return False
    parts = [part for part in normalized.split() if part]
    if len(parts) > 1 and all(part in GENERIC_KEYWORD_TERMS for part in parts):
        return False
    return True


# ── CPV scoring ─────────────────────────────────────────────────────────────
def _cpv_prefix_overlap(a: str, b: str) -> int:
    """Length of common digit prefix (CPV is hierarchical)."""
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i] and a[i].isdigit():
        i += 1
    return i


def cpv_score(product_cpv: list[str], tender_cpv: list[str]) -> tuple[float, list[str]]:
    """Score by deepest CPV prefix overlap. Returns (score, matched_codes)."""
    if not product_cpv or not tender_cpv:
        return 0.0, []
    p_codes = [c.split("-")[0].strip() for c in product_cpv if c]
    t_codes = [c.split("-")[0].strip() for c in tender_cpv if c]
    best = 0
    matched: list[str] = []
    for tc in t_codes:
        for pc in p_codes:
            depth = _cpv_prefix_overlap(pc, tc)
            if depth >= 2:
                if depth > best:
                    best = depth
                    matched = [tc]
                elif depth == best and tc not in matched:
                    matched.append(tc)
    # Linear scaling: 8-digit exact match = 1.0, 6-digit = 0.75, 4-digit = 0.5, 2-digit = 0.25
    score = min(1.0, best / 8.0)
    return score, matched[:5]


# ── Keyword scoring (Greek-aware) ───────────────────────────────────────────
def _build_term_corpus(product: CatalogProduct) -> list[str]:
    """All distinct meaningful terms representing this product."""
    terms: set[str] = set()
    # name + manufacturer + category — split into words
    for src in (product.name, product.manufacturer, product.category):
        if src:
            terms.update(t for t in keyword_set(src, min_len=3) if _is_specific_keyword_term(t))
    # synonyms & keywords are already domain-specific phrases — keep whole
    for phrase in (
        *product.effective_synonyms,
        *product.ai_generated_keywords,
    ):
        n = gnorm(phrase).strip()
        if _is_specific_keyword_term(n):
            terms.add(n)
            terms.update(t for t in keyword_set(phrase, min_len=3) if _is_specific_keyword_term(t))
    return [t for t in terms if t]


def _build_tender_text(tender: Tender) -> str:
    parts: list[str] = [tender.title or "", tender.description or ""]
    if tender.items:
        parts.extend(it.description for it in tender.items if it.description)
    extra = tender.extra_metadata or {}
    for k in ("supply_category", "title_description"):
        if v := extra.get(k):
            parts.append(str(v))
    return gnorm(" ".join(parts))


def keyword_score(product: CatalogProduct, tender: Tender) -> tuple[float, list[str]]:
    terms = _build_term_corpus(product)
    if not terms:
        return 0.0, []
    haystack = _build_tender_text(tender)
    if not haystack:
        return 0.0, []
    # Στέλεχος (stem) ανά token του tender — κάλυψη ελληνικής μορφολογίας:
    # «ανταλλακτικό/ανταλλακτικών/ανταλλακτικά» → ίδιο stem («ανταλλακτ»).
    hay_stems = {stem_token(w) for w in haystack.split() if len(w) >= 4}
    matched: list[str] = []
    for t in terms:
        if not t or not _is_specific_keyword_term(t):
            continue
        if t in haystack:
            matched.append(t)
            continue
        # Μορφολογικό match (deterministic, πιο αξιόπιστο από το fuzzy)
        if " " not in t and len(t) >= 4 and stem_token(t) in hay_stems:
            matched.append(t)
            continue
        # Tolerate small spelling variations (Greek tender PDFs are noisy)
        if len(t) >= 5 and fuzz.partial_ratio(t, haystack) >= FUZZY_TOKEN_MATCH:
            matched.append(t)
    if not matched:
        return 0.0, []
    # Diminishing returns — saturate at ~6 matches to avoid keyword spam wins
    raw = min(1.0, len(matched) / 6.0)
    # Boost if product *name* itself appears (highest-confidence signal)
    if any(t in haystack for t in keyword_set(product.name, min_len=4)):
        raw = min(1.0, raw + 0.15)
    return raw, matched[:8]


# ── Semantic scoring helpers ────────────────────────────────────────────────
def _concept_text_product(product: CatalogProduct) -> str:
    parts = [
        product.name or "",
        product.category or "",
        product.description or "",
        " ".join(product.effective_synonyms or []),
        " ".join(product.ai_generated_keywords or []),
        product.knowledge_summary or "",
    ]
    return " ".join(p for p in parts if p)


def _concept_text_tender(tender: Tender) -> str:
    parts = [tender.title or "", tender.description or "", tender.enriched_text or ""]
    if tender.items:
        parts.extend(it.description for it in tender.items if it.description)
    return " ".join(p for p in parts if p)


def _concept_set(text: str, cpv_codes: list[str] | None) -> set[str]:
    """Έννοιες από ICT taxonomy (sectors) + domain lexicons."""
    from backend.core.ai.domain_lexicons import DOMAIN_LEXICONS
    from backend.core.ai.domain_lexicons import _fold as fold_lex
    from backend.core.ai.ict_taxonomy import classify_ict_sectors

    concepts: set[str] = set()
    if not text and not cpv_codes:
        return concepts
    for slug in classify_ict_sectors(text or "", cpv_codes or [])[:4]:
        concepts.add(f"ict:{slug}")
    folded = fold_lex(text or "")
    for name, lex in DOMAIN_LEXICONS.items():
        for kw in lex["keywords"]:
            if fold_lex(kw) in folded:
                concepts.add(f"domain:{name}")
                break
    return concepts


_CONCEPT_CACHE: dict[tuple, tuple[float, list[str]]] = {}


def concept_score(product: CatalogProduct, tender: Tender) -> tuple[float, list[str]]:
    """Ντετερμινιστική επικάλυψη ΕΝΝΟΙΩΝ — «πίσω από τις λέξεις».

    Πιάνει συσχετίσεις πέρα από ακριβείς λέξεις (π.χ. «ψηφιοποίηση αρχείου»
    ⇒ digital_transformation, «backup» ⇒ data_protection) με βάση το
    ICT taxonomy και τα domain lexicons. Μηδέν όταν δεν υπάρχει κοινή
    έννοια — δεν τιμωρείται κανείς.

    Cache ανά (product, tender) εντός κύκλου: το fold μεγάλου κειμένου είναι
    ακριβό και το rematch αξιολογεί πολλά ζεύγη για το ίδιο προϊόν.
    """
    key = (
        str(getattr(product, "id", None) or product.sku or ""),
        str(getattr(product, "updated_at", None) or ""),
        str(getattr(tender, "id", None) or f"{tender.source}:{tender.source_id}"),
        str(getattr(tender, "updated_at", None) or ""),
    )
    cached = _CONCEPT_CACHE.get(key)
    if cached is not None:
        return cached
    result = _concept_score_uncached(product, tender)
    if len(_CONCEPT_CACHE) > 5000:
        _CONCEPT_CACHE.clear()
    _CONCEPT_CACHE[key] = result
    return result


def _concept_score_uncached(product: CatalogProduct, tender: Tender) -> tuple[float, list[str]]:
    product_concepts = _concept_set(_concept_text_product(product), product.ai_generated_cpv)
    if not product_concepts:
        return 0.0, []
    tender_concepts = _concept_set(_concept_text_tender(tender), tender.cpv_codes)
    if not tender_concepts:
        return 0.0, []
    shared = product_concepts & tender_concepts
    if not shared:
        return 0.0, []
    base = len(shared) / max(1, min(len(product_concepts), len(tender_concepts)))
    if any(not c.startswith("domain:") for c in shared):
        base = min(1.0, base + 0.25)
    return min(1.0, base), sorted(shared)[:6]


def normalize_semantic(cosine_sim: float) -> float:
    """Chroma returns a *distance* (1 - cosine). Some callers pass already-
    inverted similarity. We accept either and squish to [0,1] above floor."""
    s = max(0.0, min(1.0, cosine_sim))
    if s < SEMANTIC_FLOOR:
        return 0.0
    # Linear stretch from floor → 1.0
    return (s - SEMANTIC_FLOOR) / (1.0 - SEMANTIC_FLOOR)


# ── Final hybrid score ──────────────────────────────────────────────────────
@dataclass(slots=True)
class MatchCandidate:
    product: CatalogProduct
    tender: Tender
    embed_similarity: float = 0.0   # cosine 0..1 from Chroma
    rerank_similarity: float = 0.0  # Jina rerank 0..1 (=embed if rerank failed)
    ai_confidence: float = 0.0      # 0..1, set after match_gate runs
    breakdown: ScoreBreakdown = field(default_factory=ScoreBreakdown)

    @property
    def final(self) -> float:
        return self.breakdown.final


def _clip01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def retrieval_score(embed: float, rerank: float) -> float:
    """Combined retrieval-only score used to gate AI calls (no AI confidence).

    Equal weighting (50/50) so a strong rerank can rescue a weak embed and
    vice-versa. This is *not* the final persisted score.
    """
    return 0.5 * _clip01(embed) + 0.5 * _clip01(rerank)


def calibrate_ai_confidence(
    *,
    embed: float,
    rerank: float,
    cpv: float,
    keyword: float,
    ai_confidence: float,
) -> float:
    """Cap AI confidence when every deterministic signal disagrees with it."""
    ai_conf = _clip01(ai_confidence)
    retrieval = retrieval_score(embed, rerank)
    deterministic_support = max(retrieval, 0.55 * _clip01(cpv) + 0.45 * _clip01(keyword))
    if ai_conf >= 0.75 and deterministic_support < 0.45:
        return min(ai_conf, deterministic_support + 0.20)
    if ai_conf >= 0.85 and deterministic_support < 0.60:
        return min(ai_conf, deterministic_support + 0.25)
    return ai_conf


def compute_final_score(
    embed: float,
    rerank: float,
    ai_confidence: float,
    *,
    cpv: float = 0.0,
    keyword: float = 0.0,
    concept: float = 0.0,
    renormalize_on_missing_cpv: bool = True,
) -> float:
    """Deterministic final score with calibrated AI agreement.

    When CPV is missing on either side (cpv == 0) the weights are renormalized
    without the CPV term — see W_*_NOCPV. Prevents both the «δωρεάν +25»
    inflation and unfair penalization of catalogs without CPV codes.

    Φ1.2: όταν υπάρχει concept overlap (>0), τα βασικά βάρη κλιμακώνονται
    ×(1−W_CONCEPT) και προστίθεται ο όρος concept — όταν concept == 0 η
    συμπεριφορά είναι ακριβώς η παλιά.
    """
    effective_ai = calibrate_ai_confidence(
        embed=embed,
        rerank=rerank,
        cpv=cpv,
        keyword=keyword,
        ai_confidence=ai_confidence,
    )
    concept = _clip01(concept)
    scale = 1.0 - W_CONCEPT if concept > 0.0 else 1.0
    concept_term = W_CONCEPT * concept
    if renormalize_on_missing_cpv and _clip01(cpv) <= 0.0:
        return (
            W_EMBED_NOCPV * scale * _clip01(embed)
            + W_RERANK_NOCPV * scale * _clip01(rerank)
            + W_KEYWORD_NOCPV * scale * _clip01(keyword)
            + W_AI_CONF_NOCPV * scale * effective_ai
            + concept_term
        )
    return (
        W_EMBED * scale * _clip01(embed)
        + W_RERANK * scale * _clip01(rerank)
        + W_KEYWORD * scale * _clip01(keyword)
        + W_CPV * scale * _clip01(cpv)
        + W_AI_CONF * scale * effective_ai
        + concept_term
    )


def score_pair(
    product: CatalogProduct,
    tender: Tender,
    embed_similarity: float,
    rerank_similarity: float | None = None,
    ai_confidence: float = 0.0,
    *,
    semantic_keyword: float | None = None,
) -> ScoreBreakdown:
    """Compute the full ScoreBreakdown.

    ``rerank_similarity`` defaults to ``embed_similarity`` when the reranker
    was unavailable (network fallback) so the formula degrades gracefully
    instead of zeroing out 40% of the score.

    ``semantic_keyword`` (0..1, optional) is a Jina-embedding-based keyword
    overlap. It blends as ``max(literal, semantic)`` so it can rescue real
    cross-lingual synonym matches the literal scorer missed, but can never
    lower a confident literal win.
    """
    embed = _clip01(embed_similarity)
    rerank = _clip01(rerank_similarity if rerank_similarity is not None else embed_similarity)
    ai_conf = _clip01(ai_confidence)

    cpv, cpv_codes = cpv_score(product.ai_generated_cpv, tender.cpv_codes)
    kw, kw_terms = keyword_score(product, tender)
    if semantic_keyword is not None:
        kw = max(kw, _clip01(semantic_keyword))
    concept, concept_terms = concept_score(product, tender)
    sem = normalize_semantic(embed)

    effective_ai = calibrate_ai_confidence(
        embed=embed,
        rerank=rerank,
        cpv=cpv,
        keyword=kw,
        ai_confidence=ai_conf,
    )
    final = compute_final_score(embed, rerank, effective_ai, cpv=cpv, keyword=kw, concept=concept)
    return ScoreBreakdown(
        embed=round(embed, 4),
        rerank=round(rerank, 4),
        ai_confidence=round(effective_ai, 4),
        cpv=round(cpv, 4),
        keyword=round(kw, 4),
        semantic=round(sem, 4),
        concept=round(concept, 4),
        final=round(final, 4),
        matched_cpv_codes=cpv_codes,
        matched_keywords=kw_terms,
        matched_concepts=concept_terms,
    )


def max_final_with_perfect_ai(breakdown: ScoreBreakdown) -> float:
    """Upper bound on ``final`` if the AI gate returned perfect confidence (1.0).

    The deterministic terms (embed/rerank/keyword/cpv) are fixed for a pair; the
    only free variable left is the AI confidence, whose contribution is bounded
    by ``W_AI_CONF`` and the calibration cap. When the strict
    ``match_require_deterministic_support`` gate is active, a candidate whose
    ceiling is below ``persist_threshold`` can NEVER persist — so there is no
    point spending an LLM gate call on it. This lets us skip such candidates
    cheaply with zero precision loss.
    """
    embed = _clip01(breakdown.embed)
    rerank = _clip01(breakdown.rerank)
    cpv = _clip01(breakdown.cpv)
    keyword = _clip01(breakdown.keyword)
    concept = _clip01(breakdown.concept)
    effective_ai_max = calibrate_ai_confidence(
        embed=embed, rerank=rerank, cpv=cpv, keyword=keyword, ai_confidence=1.0,
    )
    scale = 1.0 - W_CONCEPT if concept > 0.0 else 1.0
    concept_term = W_CONCEPT * concept
    if cpv <= 0.0:
        return (
            W_EMBED_NOCPV * scale * embed
            + W_RERANK_NOCPV * scale * rerank
            + W_KEYWORD_NOCPV * scale * keyword
            + W_AI_CONF_NOCPV * scale * effective_ai_max
            + concept_term
        )
    deterministic = (
        W_EMBED * scale * embed
        + W_RERANK * scale * rerank
        + W_KEYWORD * scale * keyword
        + W_CPV * scale * cpv
    )
    return deterministic + W_AI_CONF * scale * effective_ai_max + concept_term


def score_candidates(
    candidates: Iterable[MatchCandidate],
    *,
    min_score: float = MIN_FINAL_SCORE,
) -> list[MatchCandidate]:
    """Score every candidate, return only those above threshold, best first."""
    out: list[MatchCandidate] = []
    for c in candidates:
        c.breakdown = score_pair(
            c.product,
            c.tender,
            c.embed_similarity,
            c.rerank_similarity,
            c.ai_confidence,
        )
        if c.breakdown.final >= min_score:
            out.append(c)
    out.sort(key=lambda c: c.breakdown.final, reverse=True)
    return out


__all__ = [
    "MatchCandidate",
    "ScoreBreakdown",
    "score_pair",
    "score_candidates",
    "compute_final_score",
    "calibrate_ai_confidence",
    "max_final_with_perfect_ai",
    "retrieval_score",
    "cpv_score",
    "keyword_score",
    "concept_score",
    "normalize_semantic",
    "W_EMBED",
    "W_RERANK",
    "W_AI_CONF",
    "W_CPV",
    "W_KEYWORD",
    "W_CONCEPT",
    "W_SEMANTIC",
    "MIN_FINAL_SCORE",
    "MIN_RETRIEVAL_SCORE",
]
