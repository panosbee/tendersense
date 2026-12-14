"""Matcher service — orchestrates candidate generation, scoring, persistence.

Two flows are supported:

- ``match_tenders(tenders)`` — called from the crawler service after tenders
  are upserted + indexed; finds the best catalog products *across all users*.

- ``rematch_user(user_id)`` — re-scores all active tenders against this user's
  catalog (e.g. when the user adds a new product or edits synonyms).
"""
from __future__ import annotations

import asyncio
import re
import time
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.ai.domain_policy import ensure_catalog_domain_policy
from backend.core.ai.match_gate import (
    MatchGateResult,
    evaluate_match_gate,
    evaluate_match_gate_batch,
    triage_candidates,
)
from backend.core.embeddings.embedder import embed_texts
from backend.core.matching.local_reranker import rerank_auto as rerank
from backend.core.matching.domain_firewall import (
    chroma_roots_for_profile,
    mongo_prefixes_for_profile,
    tender_passes_domain_firewall,
)
from backend.core.matching.engine import (
    MIN_FINAL_SCORE,
    keyword_score,
    max_final_with_perfect_ai,
    retrieval_score,
    score_pair,
)
from backend.core.matching.semantic_keywords import SemanticKeywordScorer
from backend.db.chroma import CATALOG_COLLECTION, TENDER_COLLECTION, get_collection
from backend.db.mongo import get_db
from backend.db.repositories import catalog_profile_repo, match_repo
from backend.models.catalog import CatalogProduct
from backend.models.catalog_profile import CatalogProfile
from backend.models.match import Match, ScoreBreakdown
from backend.models.tender import Tender

# Tunables
TOP_K_PRODUCTS_PER_TENDER = 120
TOP_K_TENDERS_PER_PRODUCT = 360
MONGO_TOP_K_TENDERS_PER_PRODUCT = 360
MONGO_RETRIEVAL_PRIOR_SIMILARITY = 0.36
MAX_TEXT_RETRIEVAL_TERMS = 12
RETRIEVAL_EMBEDDING_BATCH_SIZE = 64


# ── Helpers ─────────────────────────────────────────────────────────────────
def _chroma_distance_to_similarity(dist: float | None) -> float:
    """Chroma 'cosine' returns distance = 1 - cos_sim (range [0,2])."""
    if dist is None:
        return 0.0
    sim = 1.0 - float(dist)
    return max(0.0, min(1.0, sim))


def _settings_int(name: str, default: int, *, minimum: int = 1) -> int:
    try:
        value = int(getattr(get_settings(), name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, value)


def _retrieval_limit(name: str, default: int) -> int:
    return _settings_int(name, default, minimum=1)


def _clip_text(value: str | None, limit: int) -> str:
    text = re.sub(r"\s+", " ", (value or "")).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].strip()


def _for_rerank_query(value: str) -> str:
    return _clip_text(value, _retrieval_limit("match_rerank_query_max_chars", 6000))


def _for_rerank_document(value: str) -> str:
    return _clip_text(value, _retrieval_limit("match_rerank_document_max_chars", 4000))


def _dedupe_queries(parts: Iterable[str], *, limit: int) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in parts:
        text = _clip_text(raw, 9000)
        key = text.casefold()
        if len(key) < 4 or key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def _doc_to_product(doc: dict[str, Any]) -> CatalogProduct:
    return CatalogProduct.model_validate(doc)


def _doc_to_tender(doc: dict[str, Any]) -> Tender:
    return Tender.model_validate(doc)


async def _load_products_by_embedding_ids(
    embedding_ids: list[str],
) -> dict[str, CatalogProduct]:
    """embedding_id format: ``product_<user_id>_<sku>``."""
    if not embedding_ids:
        return {}
    db = get_db()
    out: dict[str, CatalogProduct] = {}
    cursor = db.catalogs.find({"embedding_id": {"$in": embedding_ids}, "active": True, "deleted_at": None})
    async for d in cursor:
        try:
            p = _doc_to_product(d)
            if p.embedding_id:
                out[p.embedding_id] = p
        except Exception as e:
            logger.warning("Bad catalog doc {}: {}", d.get("_id"), e)
    return out


def _tender_contract_type(tender: Tender) -> str | None:
    """Είδος σύμβασης/διαδικασίας από source metadata (best effort)."""
    meta = tender.extra_metadata or {}
    for key in ("contract_type", "type_of_procedure", "procedure_type", "type"):
        value = meta.get(key)
        if value:
            return str(value)[:80]
    return None


def _build_match(
    *,
    product: CatalogProduct,
    tender: Tender,
    breakdown,
    gate: MatchGateResult | None = None,
) -> Match:
    from backend.core.geo.regions import region_from_organization

    match = Match(
        user_id=product.user_id,
        tender_id=tender.id,  # type: ignore[arg-type]
        product_id=product.id,  # type: ignore[arg-type]
        tender_source=tender.source,
        tender_source_id=tender.source_id,
        tender_title=tender.title,
        tender_authority_name=tender.authority_name,
        tender_deadline=tender.deadline,
        tender_published_at=tender.published_at,
        tender_estimated_value_eur=tender.estimated_value_eur,
        tender_url=tender.url,
        tender_cpv_codes=list(tender.cpv_codes or []),
        tender_authority_id=tender.authority_id,
        tender_region=region_from_organization(tender.authority_name),
        tender_contract_type=_tender_contract_type(tender),
        product_sku=product.sku,
        product_name=product.name,
        product_kind=product.kind,
        score=breakdown.final,
        score_breakdown=breakdown,
    )
    if gate is not None:
        match.ai_gate_decision = gate.decision
        match.ai_gate_confidence = gate.confidence
        match.ai_gate_reason = gate.reason
        match.ai_gate_required_item = gate.required_item
        match.ai_gate_offered_item = gate.offered_item
        match.ai_gate_matched_concepts = gate.matched_concepts
        match.ai_gate_missing_requirements = gate.missing_requirements
        match.ai_gate_risk_level = gate.risk_level
        match.ai_gate_cost_eur = gate.cost_eur
    return match


async def _expiry_radar_hits(tender: Tender) -> list[dict[str, Any]]:
    """Συμβάσεις ΚΗΜΔΗΣ που λήγουν σύντομα και σχετίζονται με το tender.

    BI cross-feed στο matching: το match αποκτά σήμα «ραντάρ» όταν ο ίδιος
    φορέας έχει συμβάσεις ίδιας κατηγορίας που λήγουν — η προμήθεια του
    tender είναι πιθανή ανανέωση. ΔΕΝ αλλάζει το score — μόνο πληροφορεί.
    Cache: 10 λεπτά ανά tender source_id (τα tenders επαναλαμβάνονται σε
    πολλά matches).
    """
    import re

    from backend.core.bi import EXPIRIES
    from backend.db.mongo import get_db

    key = tender.source_id
    cached = _RADAR_CACHE.get(key)
    if cached and time.monotonic() - cached[0] < 600:
        return cached[1]

    db = get_db()
    cpv_prefixes: set[str] = set()
    for code in tender.cpv_codes or []:
        digits = "".join(ch for ch in code if ch.isdigit())
        if len(digits) >= 6:
            cpv_prefixes.add(digits[:6])
    hits: list[dict[str, Any]] = []
    if cpv_prefixes:
        org_term = re.escape((tender.authority_name or "").strip()[:40])
        q: dict[str, Any] = {
            "days_until_expiry": {"$gte": 0, "$lte": 365},
            "$or": [
                {"cpvs": {"$in": list(cpv_prefixes)}},
                {"organization_name": {"$regex": org_term, "$options": "i"}},
            ],
        }
        cursor = db[EXPIRIES].find(q).sort("computed_expiry", 1).limit(3)
        async for doc in cursor:
            hits.append({
                "adam": doc.get("adam"),
                "title": (doc.get("title") or "")[:120],
                "days_until_expiry": doc.get("days_until_expiry"),
                "contractors": [c.get("name") for c in (doc.get("contractors") or [])][:3],
                "total_cost_eur": doc.get("total_cost_without_vat") or doc.get("total_cost_with_vat"),
            })
    _RADAR_CACHE[key] = (time.monotonic(), hits)
    return hits


_RADAR_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}


async def _evaluate_gate_or_reject(
    *, product: CatalogProduct, tender: Tender, breakdown
) -> MatchGateResult | None:
    if not get_settings().match_ai_gate_enabled:
        return None
    try:
        return await evaluate_match_gate(product=product, tender=tender, breakdown=breakdown)
    except Exception as e:
        logger.warning(
            "match AI gate failed closed for tender={} product={}: {}",
            tender.source_id, product.sku, e,
        )
        return MatchGateResult(
            decision="incompatible",
            confidence=1.0,
            reason="Το AI compatibility gate απέτυχε τεχνικά και το match δεν αποθηκεύεται.",
            risk_level="high",
        )


async def _drop_rejected_unreviewed_match(
    *, product: CatalogProduct, tender: Tender
) -> None:
    if tender.id is None or product.id is None:
        return
    deleted = await match_repo.delete_unreviewed_pair(
        product.user_id, tender.id, product.id  # type: ignore[arg-type]
    )
    if deleted:
        logger.info(
            "matcher: removed stale unreviewed match tender={} product={}",
            tender.source_id, product.sku,
        )


async def _escalate_ambiguous_gates(
    *,
    product: CatalogProduct,
    candidates: list[tuple[Tender, ScoreBreakdown]],
    gates_by_key: dict[str, MatchGateResult],
) -> dict[str, MatchGateResult]:
    """Re-evaluate ambiguous batch verdicts with the single two-pass gate.

    Batched verdicts are cheap and fast; when one lands in the ambiguous
    confidence window (lo ≤ conf < hi) we spend a single two-pass call to
    settle it. Bounded by the candidates list itself — only ambiguous,
    non-rejected pairs pay the extra cost.
    """
    settings = get_settings()
    if not settings.match_ai_gate_two_pass_enabled:
        return gates_by_key
    lo = settings.match_ai_gate_two_pass_lo
    hi = settings.match_ai_gate_two_pass_hi
    escalated = 0
    for tender, prelim in candidates:
        key = f"{tender.source}:{tender.source_id}"
        gate = gates_by_key.get(key)
        if (
            gate is None
            or gate.decision == "incompatible"
            or not (lo <= gate.confidence < hi)
        ):
            continue
        try:
            if settings.match_review_board_enabled:
                from backend.core.ai.review_board import run_review_board

                board = await run_review_board(
                    product=product, tender=tender, breakdown=prelim,
                )
                settled = board.verdict
                logger.info(
                    "matcher: review board product={} tender={}: {} {:.2f} -> {} {:.2f} [{}]",
                    product.sku, tender.source_id,
                    gate.decision, gate.confidence,
                    settled.decision, settled.confidence, board.agreement,
                )
            else:
                settled = await evaluate_match_gate(
                    product=product, tender=tender, breakdown=prelim,
                )
                logger.info(
                    "matcher: two-pass escalation product={} tender={}: {} {:.2f} -> {} {:.2f}",
                    product.sku, tender.source_id,
                    gate.decision, gate.confidence,
                    settled.decision, settled.confidence,
                )
            gates_by_key[key] = settled
            escalated += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "matcher: two-pass escalation failed product={} tender={}: {}",
                product.sku, tender.source_id, exc,
            )
    if escalated:
        logger.info(
            "matcher: escalated {} ambiguous verdict(s) for product={}",
            escalated, product.sku,
        )
    return gates_by_key


def _resolve_final_for_persist(
    *,
    final_breakdown: ScoreBreakdown,
    ai_conf: float,
    persist_threshold: float,
    ai_gate_enabled: bool,
) -> tuple[bool, float]:
    """Decide whether a gate-accepted candidate should persist, and its score.

    Precision rule (``match_require_deterministic_support=True``, default): a
    positive AI verdict is NECESSARY but NOT SUFFICIENT. The deterministic
    hybrid score (embed/rerank/keyword/cpv + calibrated AI confidence) must
    clear ``persist_threshold`` on its own. A strong AI verdict only adds a
    bounded ranking lift to matches that already passed — it can never rescue a
    weak deterministic score. This is what stops the system persisting
    "generic", same-domain-but-wrong-product matches.

    Legacy behaviour (setting False): the AI verdict overrides the score via an
    acceptance floor (``final = max(final, threshold + lift)``).
    """
    s = get_settings()
    raw_final = float(final_breakdown.final)
    if not ai_gate_enabled:
        return raw_final >= persist_threshold, raw_final
    confidence_lift = max(0.0, ai_conf - s.match_ai_gate_min_confidence)
    if s.match_require_deterministic_support:
        if raw_final < persist_threshold:
            return False, raw_final
        lifted = min(1.0, raw_final + confidence_lift * s.match_ai_acceptance_floor_weight)
        return True, lifted
    floor = min(1.0, persist_threshold + confidence_lift * 0.55)
    return True, max(raw_final, floor)


def _product_retrieval_terms(product: CatalogProduct) -> list[str]:
    raw_terms: list[str] = []
    raw_terms.extend(product.ai_generated_keywords)
    raw_terms.extend(product.effective_synonyms)
    raw_terms.extend([product.name, product.category or "", product.manufacturer or ""])

    seen: set[str] = set()
    terms: list[str] = []
    for raw in raw_terms:
        for part in re.split(r"[,;/|()\[\]\s]+", raw or ""):
            term = part.strip(" .:-_")
            key = term.casefold()
            if len(key) < 3 or key in seen:
                continue
            if key.isdigit() and len(key) < 4:
                continue
            seen.add(key)
            terms.append(term)
            if len(terms) >= MAX_TEXT_RETRIEVAL_TERMS:
                return terms
    return terms


async def _mongo_tender_candidates_for_product(
    product: CatalogProduct,
    *,
    profile_cpv_roots: list[str] | None = None,
) -> dict[tuple[str, str], tuple[Tender, float]]:
    db = get_db()
    candidates: dict[tuple[str, str], tuple[Tender, float]] = {}
    mongo_limit = _retrieval_limit("match_mongo_top_k_tenders_per_product", MONGO_TOP_K_TENDERS_PER_PRODUCT)

    async def _add_cursor(cursor) -> None:
        async for doc in cursor:
            try:
                tender = _doc_to_tender(doc)
            except Exception as exc:
                logger.warning("Bad tender doc {}: {}", doc.get("_id"), exc)
                continue
            if tender.status != "active" or tender.id is None:
                continue
            key = (tender.source, tender.source_id)
            existing = candidates.get(key)
            if existing is None or existing[1] < MONGO_RETRIEVAL_PRIOR_SIMILARITY:
                candidates[key] = (tender, MONGO_RETRIEVAL_PRIOR_SIMILARITY)

    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    # Root-cause fix (3/10): candidates ΜΟΝΟ με μελλοντική προθεσμία — ποτέ
    # ληγμένα ή χωρίς ημερομηνία (βρέθηκαν 16.665 ληγμένα «active» και
    # δημιουργούσαν matches-σκουπίδια). $and ώστε να μη συγκρούεται με τα
    # κατά-κλάδο $or των retrieval branches.
    base_q: dict[str, Any] = {
        "status": "active",
        "duplicate_of": {"$exists": False},
        "$and": [{"deadline": {"$gte": now}}],
    }

    # If we have catalog-level CPV roots, add a third retrieval branch so we
    # capture tenders whose CPV merely *starts with* the user's domain roots
    # (e.g. product CPV 33141100 should also pull tenders tagged 33620000).
    if profile_cpv_roots:
        root_min_digits = max(2, int(get_settings().match_cpv_root_min_digits))
        root_patterns = [
            {"cpv_codes": {"$regex": f"^{re.escape(root)}"}}
            for root in profile_cpv_roots
            if root and root.isdigit() and len(root) >= root_min_digits
        ]
        if root_patterns:
            await _add_cursor(
                db.tenders.find({**base_q, "$or": root_patterns})
                .sort([("deadline", 1), ("published_at", -1)])
                .limit(mongo_limit)
            )

    cpv_codes = [code for code in product.ai_generated_cpv if code]
    if cpv_codes:
        await _add_cursor(
            db.tenders.find({**base_q, "cpv_codes": {"$in": cpv_codes}})
            .sort([("deadline", 1), ("published_at", -1)])
            .limit(mongo_limit)
        )

    terms = _product_retrieval_terms(product)
    if terms:
        text_or: list[dict[str, Any]] = []
        for term in terms:
            pattern = re.escape(term)
            text_or.append({"title": {"$regex": pattern, "$options": "i"}})
            text_or.append({"description": {"$regex": pattern, "$options": "i"}})
        await _add_cursor(
            db.tenders.find({**base_q, "$or": text_or})
            .sort([("deadline", 1), ("published_at", -1)])
            .limit(mongo_limit)
        )

    return candidates


# ── Domain pre-filtering (uses CatalogProfile) ──────────────────────────────
def _chroma_cpv_root_filter(cpv_roots: list[str]) -> dict[str, Any] | None:
    """Build a Chroma ``where`` clause that selects vectors whose tender has
    at least one of the catalog's CPV roots. Returns ``None`` if no roots are
    given (caller should not pass a where clause in that case).
    """
    roots = [r for r in cpv_roots if r and len(r) == 2 and r.isdigit()]
    if not roots:
        return None
    if len(roots) == 1:
        return {f"cpv_root_{roots[0]}": True}
    return {"$or": [{f"cpv_root_{r}": True} for r in roots]}


def _tender_cpv_roots(t: Tender) -> set[str]:
    out: set[str] = set()
    for code in t.cpv_codes or []:
        digits = "".join(ch for ch in (code or "") if ch.isdigit())
        if len(digits) >= 2:
            out.add(digits[:2])
    return out


def _user_ids_for_cpv_root_match(
    profiles: dict[ObjectId, CatalogProfile],
    tender_roots: set[str],
) -> set[ObjectId]:
    """Return user_ids whose catalog profile overlaps with the given tender
    roots. Users without any CPV roots are *included* (the matcher should
    still consider them — they may not have CPV-tagged products yet)."""
    matched: set[ObjectId] = set()
    for uid, profile in profiles.items():
        if not profile.cpv_roots:
            matched.add(uid)
            continue
        if tender_roots and any(r in profile.cpv_roots for r in tender_roots):
            matched.add(uid)
    return matched


async def _load_all_catalog_profiles() -> dict[ObjectId, CatalogProfile]:
    """Load all catalog profiles into memory. The collection is small (one
    doc per user) so a full scan is cheap."""
    db = get_db()
    out: dict[ObjectId, CatalogProfile] = {}
    cursor = db.catalog_profiles.find({})
    async for doc in cursor:
        try:
            profile = CatalogProfile(**doc)
            if profile.user_id is not None:
                out[profile.user_id] = profile
        except Exception as exc:  # noqa: BLE001
            logger.warning("matcher: skip malformed catalog_profile {}: {}", doc.get("_id"), exc)
    return out


async def _load_user_persist_thresholds() -> dict[ObjectId, float]:
    """Load each user's per-user ``match_settings.persist_threshold``.

    Falls back to :data:`MIN_FINAL_SCORE` if the field is missing or invalid.
    """
    db = get_db()
    out: dict[ObjectId, float] = {}
    cursor = db.users.find({}, {"_id": 1, "match_settings": 1})
    async for doc in cursor:
        uid = doc.get("_id")
        if not isinstance(uid, ObjectId):
            continue
        ms = doc.get("match_settings") or {}
        try:
            threshold = float(ms.get("persist_threshold", MIN_FINAL_SCORE))
        except (TypeError, ValueError):
            threshold = MIN_FINAL_SCORE
        out[uid] = max(MIN_FINAL_SCORE, threshold)
    return out


# ── Main entry: tender-driven (called after crawl) ──────────────────────────
async def _active_user_ids() -> set[str]:
    """User ids με ενεργή άδεια και ενεργό λογαριασμό.

    Οικονομία LLM: catalogs από expired/revoked/διαγραμμένους χρήστες ΔΕΝ
    μπαίνουν στο match. Δεν απαιτείται πρόσφατο login: ένας live πελάτης
    με ενεργή άδεια πρέπει να παίρνει matches ακόμα κι αν δεν μπήκε τις
    τελευταίες 72 ώρες.
    """
    db = get_db()
    ids: set[str] = set()
    async for u in db["users"].find({"active": True, "license_status": "active"}):
        ids.add(str(u.get("_id")))
    return ids


async def match_tenders(
    tenders: Iterable[Tender], *, enrich_thin: bool = True,
) -> dict[str, int]:
    """For each tender, query catalog Chroma for top-K candidates from any
    user, score, and persist matches above threshold."""
    tenders = [t for t in tenders if t.id is not None]
    if not tenders:
        return {"tenders": 0, "matches_persisted": 0, "candidates_scored": 0}

    catalog_coll = get_collection(CATALOG_COLLECTION)
    if catalog_coll.count() == 0:
        from backend.db.chroma import qdrant_last_error

        err = qdrant_last_error()
        if err:
            raise RuntimeError(
                "Qdrant unavailable during catalog matching: "
                + str(err.get("error") or err))
        logger.info("matcher: catalog collection is empty — nothing to match")
        return {"tenders": len(tenders), "matches_persisted": 0, "candidates_scored": 0}
    # Χωρίς ενεργούς χρήστες: skip ΟΛΟ το LLM scoring. Fail-open: αν ο
    # έλεγχος σκάσει, συνεχίζουμε κανονικά.
    try:
        active_ids = await _active_user_ids()
    except Exception as exc:  # noqa: BLE001
        logger.warning("matcher: active-user check failed (continuing): {}", exc)
        active_ids = None
    if active_ids is not None and not active_ids:
        logger.info(
            "matcher: no active users (active account + active license) — skipping LLM scoring")
        return {"tenders": len(tenders), "matches_persisted": 0,
                "candidates_scored": 0, "skipped_no_active_users": 1}
    # Pre-load catalog profiles once per batch so we can prune unrelated users
    # before doing the expensive per-product scoring.
    catalog_profiles = await _load_all_catalog_profiles()
    user_persist_thresholds = await _load_user_persist_thresholds()

    # Γεωγραφικό scope ΙΣΧΥΕΙ και στο tender-driven flow (όχι μόνο rematch):
    # η δήλωση περιφερειών του χρήστη είναι ρητή εντολή — μένει βέτο.
    from backend.core.geo.regions import tender_passes_region, user_regions

    geo_regions_cache: dict[ObjectId, list[str]] = {}

    async def _user_regions_cached(uid: ObjectId) -> list[str]:
        if uid not in geo_regions_cache:
            geo_regions_cache[uid] = await user_regions(uid)
        return geo_regions_cache[uid]

    # Enrich thin tenders via local fetch so embed/rerank have something to
    # bite into. This mutates the in-memory ``Tender`` objects and persists
    # the enriched text so subsequent runs are cheap.
    if enrich_thin:
        try:
            from backend.core.ingestion.tender_enrichment import enrich_tenders_bulk
            enriched_count = await enrich_tenders_bulk(list(tenders))
            if enriched_count:
                logger.info("matcher: enriched {} thin tenders before scoring", enriched_count)
        except Exception as exc:  # noqa: BLE001
            logger.warning("matcher: tender enrichment skipped due to error: {}", exc)

    persisted = 0
    scored = 0
    not_sent_to_llm_cap = 0
    domain_filtered = 0
    domain_warned = 0
    rejected_ai = 0
    accepted_ai = 0
    dropped_low_final = 0
    pending_gate: dict[ObjectId, list[tuple[CatalogProduct, Tender, float, float, Any]]] = defaultdict(list)
    semantic_scorer = SemanticKeywordScorer()

    for tender in tenders:
        query_text = _tender_query_text(tender)
        if not query_text.strip():
            continue

        # Catalog profile / CPV roots are useful retrieval context, but they
        # must not veto a tender before the LLM sees the product-vs-tender pair.

        retrieval_queries = _tender_retrieval_queries(tender)
        if not retrieval_queries:
            continue
        try:
            embeddings = embed_texts(retrieval_queries, query=True)
        except Exception as e:
            logger.warning("matcher: tender query embedding failed for {}: {}", tender.source_id, e)
            continue

        product_scores: dict[str, float] = {}
        product_limit = _retrieval_limit("match_retrieval_top_k_products_per_tender", TOP_K_PRODUCTS_PER_TENDER)
        for emb in embeddings:
            try:
                res = catalog_coll.query(
                    query_embeddings=[emb],
                    n_results=product_limit,
                    include=["distances", "metadatas"],
                )
            except Exception as e:
                logger.warning("matcher: chroma query failed for {}: {}", tender.source_id, e)
                continue
            ids_row = (res.get("ids") or [[]])[0]
            dists_row = (res.get("distances") or [[]])[0]
            for eid, dist in zip(ids_row, dists_row, strict=False):
                if not eid:
                    continue
                sim = _chroma_distance_to_similarity(dist)
                if sim > product_scores.get(eid, 0.0):
                    product_scores[eid] = sim

        if not product_scores:
            continue
        ranked_ids = sorted(product_scores, key=product_scores.get, reverse=True)
        products_by_eid = await _load_products_by_embedding_ids(ranked_ids)

        candidates: list[tuple[CatalogProduct, float]] = []
        for eid in ranked_ids:
            p = products_by_eid.get(eid)
            if not p or not p.active:
                continue
            candidates.append((p, product_scores[eid]))
        rerank_limit = _retrieval_limit("match_jina_rerank_candidates_per_tender", 90)
        rerank_pool = candidates[:rerank_limit]
        ranked_candidates = await asyncio.to_thread(
            _rerank_product_candidates, query_text, rerank_pool
        )
        ranked_candidates.extend((product, sim, sim) for product, sim in candidates[rerank_limit:])

        for product, embed_sim, rerank_sim in ranked_candidates:
            scored += 1
            if product.id is None:
                continue
            # Οικονομία LLM: προϊόντα χρηστών χωρίς active license ΔΕΝ
            # περνάνε το gate (ορφανά catalogs διαγραμμένων χρηστών).
            if active_ids is not None and str(product.user_id) not in active_ids:
                continue
            profile = catalog_profiles.get(product.user_id)  # type: ignore[arg-type]
            # AI-first: το domain firewall ΔΕΝ κάνει πλέον pre-LLM βέτο —
            # ο DeepSeek βλέπει το ζεύγος (με τα CPV του στο prompt) και
            # κρίνει. Μετράμε απλώς τις domain ασυμφωνίες (διαφάνεια).
            passes_domain, _domain_reason = tender_passes_domain_firewall(tender, profile)
            if not passes_domain:
                domain_warned += 1
            # Γεωγραφική δήλωση χρήστη — μένει βέτο (ρητή εντολή).
            user_regions_list = await _user_regions_cached(product.user_id)
            if user_regions_list and not tender_passes_region(tender.authority_name, user_regions_list):
                domain_filtered += 1
                continue
            prelim = score_pair(product, tender, embed_sim, rerank_sim, ai_confidence=0.0)
            pending_gate[product.id].append((product, tender, embed_sim, rerank_sim, prelim))

    for _product_id, pairs in pending_gate.items():
        if not pairs:
            continue
        product = pairs[0][0]
        pairs.sort(key=lambda item: retrieval_score(item[2], item[3]), reverse=True)
        llm_candidate_limit = max(1, int(get_settings().match_ai_gate_llm_candidates_per_product))
        if len(pairs) > llm_candidate_limit:
            not_sent_to_llm_cap += len(pairs) - llm_candidate_limit
        pairs = pairs[:llm_candidate_limit]

        # Deterministic pre-filter: skip the expensive LLM gate for candidates
        # that can never clear the persist threshold even with a perfect AI
        # verdict (strict deterministic-support gate). Zero precision loss.
        settings = get_settings()
        user_threshold = user_persist_thresholds.get(product.user_id, MIN_FINAL_SCORE)
        if (
            settings.match_ai_gate_enabled
            and settings.match_ai_gate_prefilter_enabled
            and settings.match_require_deterministic_support
        ):
            kept_pairs = []
            for item in pairs:
                if max_final_with_perfect_ai(item[4]) >= user_threshold:
                    kept_pairs.append(item)
                else:
                    rejected_ai += 1
                    await _drop_rejected_unreviewed_match(product=item[0], tender=item[1])
            if len(kept_pairs) != len(pairs):
                logger.info(
                    "matcher: product={} deterministic pre-filter kept {}/{} candidates for LLM gate (skipped {} that cannot reach threshold={:.2f})",
                    product.sku, len(kept_pairs), len(pairs),
                    len(pairs) - len(kept_pairs), user_threshold,
                )
            pairs = kept_pairs
        if not pairs:
            continue

        sem_kw_by_key = await semantic_scorer.score_many(
            product, [tender for _p, tender, _e, _r, _pl in pairs]
        )
        gates_by_key: dict[str, MatchGateResult] = {}
        ai_gate_enabled = get_settings().match_ai_gate_enabled
        if ai_gate_enabled:
            try:
                logger.info(
                    "matcher: product={} sending {}/{} candidates to DeepSeek LLM gate",
                    product.sku, len(pairs), len(pairs),
                )
                gates_by_key = await evaluate_match_gate_batch(
                    product=product,
                    candidates=[(tender, prelim) for _p, tender, _e, _r, prelim in pairs],
                )
                gates_by_key = await _escalate_ambiguous_gates(
                    product=product,
                    candidates=[(tender, prelim) for _p, tender, _e, _r, prelim in pairs],
                    gates_by_key=gates_by_key,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "matcher: batch AI gate failed for product={}: {}",
                    product.sku, exc,
                )

        for product, tender, embed_sim, rerank_sim, _prelim in pairs:
            gate = gates_by_key.get(f"{tender.source}:{tender.source_id}")
            if gate is not None and not gate.accepted:
                rejected_ai += 1
                logger.info(
                    "matcher: rejected by AI gate tender={} product={} decision={} confidence={:.2f} reason={}",
                    tender.source_id, product.sku, gate.decision, gate.confidence,
                    (gate.reason or "")[:160],
                )
                # Technical error → confidence 0 — ΔΕΝ διαγράφουμε matches
                if gate.confidence > 0.0:
                    await _drop_rejected_unreviewed_match(product=product, tender=tender)
                continue
            if ai_gate_enabled and gate is None:
                rejected_ai += 1
                continue
            accepted_ai += 1
            ai_conf = float(gate.confidence) if gate is not None else 0.0
            final_breakdown = score_pair(
                product, tender, embed_sim, rerank_sim, ai_confidence=ai_conf,
                semantic_keyword=sem_kw_by_key.get(f"{tender.source}:{tender.source_id}"),
            )
            user_threshold = user_persist_thresholds.get(product.user_id, MIN_FINAL_SCORE)
            should_persist, final_score = _resolve_final_for_persist(
                final_breakdown=final_breakdown,
                ai_conf=ai_conf,
                persist_threshold=user_threshold,
                ai_gate_enabled=ai_gate_enabled,
            )
            if not should_persist:
                dropped_low_final += 1
                logger.info(
                    "matcher: AI accepted but deterministic score BELOW threshold tender={} product={} final={:.2f} threshold={:.2f} (embed={:.2f} rerank={:.2f} cpv={:.2f} kw={:.2f} ai={:.2f})",
                    tender.source_id, product.sku,
                    final_breakdown.final, user_threshold,
                    embed_sim, rerank_sim, final_breakdown.cpv, final_breakdown.keyword, ai_conf,
                )
                await _drop_rejected_unreviewed_match(product=product, tender=tender)
                continue
            final_breakdown.final = final_score
            match = _build_match(
                product=product, tender=tender, breakdown=final_breakdown, gate=gate
            )
            radar = await _expiry_radar_hits(tender)
            if radar:
                match.expiry_radar_hits = radar
            await match_repo.upsert_match(match)
            persisted += 1

    logger.info(
        "matcher: tenders={} scored={} domain_warned={} not_sent_to_llm_cap={} ai_rejected={} ai_accepted={} dropped_low_final={} persisted={}",
        len(tenders), scored, domain_warned, not_sent_to_llm_cap,
        rejected_ai, accepted_ai, dropped_low_final, persisted,
    )
    result = {
        "tenders": len(tenders),
        "candidates_scored": scored,
        "domain_warned": domain_warned,
        "matches_persisted": persisted,
    }
    try:
        from backend.api.health import record_match_cycle
        record_match_cycle(result)
    except Exception:
        pass
    return result


# ── Reverse flow: re-match a single user's catalog vs. all active tenders ───
# Global per-user guard: το rematch μπορεί να ξεκινήσει από ΠΟΛΛΑ σημεία
# (approve→catalog_scan, χειροκίνητο κουμπί, KB completion, scheduler) — δεν
# επιτρέπουμε ποτέ δύο παράλληλα για τον ίδιο χρήστη (διπλό κόστος + races).
# Ο έλεγχος γίνεται με DB LEASE (core/jobs/leases.py) ώστε να καλύπτει και
# τους 3 uvicorn workers — όχι in-process lock.
_REMATCH_LEASE_TTL_SEC = 2700


async def rematch_user(
    user_id: ObjectId,
    *,
    skus: list[str] | None = None,
) -> dict[str, int]:
    # Ωράριο: Δευ 06:00 → Παρ 15:00 (Europe/Athens). Εκτός ωραρίου δεν τρέχει
    # τίποτα — ούτε triggers ούτε χειροκίνητα (κρατίζεται στην ουρά).
    from backend.core.matching.rematch_window import rematch_window_open

    if get_settings().rematch_window_enabled and not rematch_window_open():
        logger.info(
            "rematch_user[{}]: εκτός ωραρίου (Δευ 06:00 → Παρ 15:00) — skip",
            user_id,
        )
        return {"products": 0, "matches_persisted": 0,
                "candidates_scored": 0, "skipped": "outside_window"}

    # DB lease ΑΝΤΙ for in-process lock: το web τρέχει 3 workers, άρα το
    # ίδιο rematch θα μπορούσε να ξεκινήσει δύο φορές σε δύο διεργασίες.
    from backend.core.jobs.leases import acquire_lease, make_owner, release_lease

    lease_key = str(user_id)
    owner = make_owner("rematch")
    if not await acquire_lease("rematch_user", lease_key,
                               ttl_sec=_REMATCH_LEASE_TTL_SEC, owner=owner):
        logger.warning("rematch_user[{}]: already running (lease) — skipping duplicate trigger", user_id)
        return {"products": 0, "matches_persisted": 0, "candidates_scored": 0, "skipped": "already_running"}
    try:
        return await _rematch_user_locked(user_id, skus=skus)
    finally:
        await release_lease("rematch_user", lease_key, owner)


async def _write_rematch_progress(
    user_id: ObjectId,
    *,
    total: int,
    product_sku: str,
    stage: str,
    matches_persisted: int,
    candidates_scored: int,
) -> None:
    """Ζωντανή πρόοδος rematch — το UI την poll-άρει μέσω /api/matches/rematch/status."""
    from datetime import datetime, timezone

    try:
        await get_db().rematch_progress.update_one(
            {"user_id": user_id},
            {"$set": {
                "total_products": total,
                "current_product": product_sku,
                "stage": stage,
                "matches_persisted": matches_persisted,
                "candidates_scored": candidates_scored,
                "updated_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
            }},
            upsert=True,
        )
    except Exception:  # noqa: BLE001
        pass


async def _rematch_user_locked(
    user_id: ObjectId,
    *,
    skus: list[str] | None = None,
) -> dict[str, int]:
    db = get_db()
    query: dict[str, Any] = {"user_id": user_id, "active": True, "deleted_at": None}
    if skus:
        # Targeted rematch: μόνο τα συγκεκριμένα προϊόντα (π.χ. μετά από
        # edit ενός SKU) — όχι πλήρες re-score του καταλόγου.
        query["sku"] = {"$in": skus}
    products_cursor = db.catalogs.find(query)
    products = [_doc_to_product(d) async for d in products_cursor]
    if not products:
        logger.warning("rematch_user[{}]: no active products (skus={}) — nothing to match",
                       user_id, skus)
        return {"products": 0, "matches_persisted": 0, "candidates_scored": 0}

    # Per-user persist threshold (overrides system MIN_FINAL_SCORE upward only)
    user_doc = await db.users.find_one({"_id": user_id}, {"match_settings": 1})
    persist_threshold = MIN_FINAL_SCORE
    if user_doc and isinstance(user_doc.get("match_settings"), dict):
        try:
            persist_threshold = max(
                MIN_FINAL_SCORE,
                float(user_doc["match_settings"].get("persist_threshold", MIN_FINAL_SCORE)),
            )
        except (TypeError, ValueError):
            persist_threshold = MIN_FINAL_SCORE

    profile = await catalog_profile_repo.get_profile(user_id)
    if skus is None and (profile is None or profile.product_count != len(products)):
        from backend.core.ai.domain_detector import detect_catalog_domain

        detection = await detect_catalog_domain(user_id, products=products)
        profile = detection.profile
    elif skus is None and get_settings().domain_policy_enabled:
        profile = await ensure_catalog_domain_policy(user_id=user_id, profile=profile, products=products)

    # Φ0.4 — ζεύγη που ο χρήστης απέρριψε: δεν ξανα-αξιολογούνται (κόβει
    # θόρυβο + LLM κόστος). Το feedback τους είναι ανά πάσα στιγμή ανακλήσιμο.
    dismissed_pairs = await match_repo.list_dismissed_pair_keys(user_id)

    # ΜΙΑ πηγή αλήθειας domain: DomainScope (manual > policy > detected).
    from backend.core.ai.domain_scope import build_domain_scope

    scope = build_domain_scope(profile, user_id)
    profile_cpv_roots = sorted(scope.roots)
    profile_mongo_prefixes = sorted(scope.prefixes)
    chroma_where_base: dict[str, Any] = {"status": "active"}
    chroma_where: dict[str, Any]
    cpv_root_filter = _chroma_cpv_root_filter(profile_cpv_roots)
    if cpv_root_filter:
        chroma_where = {"$and": [chroma_where_base, cpv_root_filter]}
        logger.info(
            "matcher rematch_user[{}]: domain scope pre-filter roots={} mongo_prefixes={} manual={} policy={}",
            user_id, profile_cpv_roots, profile_mongo_prefixes,
            scope.has_manual, scope.has_policy,
        )
    else:
        chroma_where = chroma_where_base
        logger.info(
            "matcher rematch_user[{}]: no CPV root filter (profile={} cpv_roots={})",
            user_id, "yes" if profile else "missing", profile_cpv_roots,
        )

    tender_coll = get_collection(TENDER_COLLECTION)
    tender_vector_count = tender_coll.count()
    if tender_vector_count == 0:
        from backend.db.chroma import qdrant_last_error

        err = qdrant_last_error()
        if err:
            raise RuntimeError(
                "Qdrant unavailable during tender matching: "
                + str(err.get("error") or err))

    persisted = 0
    scored = 0
    rejected_ai = 0
    domain_filtered = 0
    domain_warned = 0
    domain_filter_reasons: dict[str, int] = defaultdict(int)
    not_sent_to_llm_cap = 0
    dropped_low_final = 0
    accepted_ai = 0
    pending_by_product: list[
        tuple[CatalogProduct, list[tuple[Tender, float, float, Any]], dict[str, float]]
    ] = []
    semantic_scorer = SemanticKeywordScorer()
    product_query_lists = [_product_retrieval_queries(product) for product in products]
    product_embeddings: list[list[list[float]]] = [[] for _ in products]
    flat_queries: list[str] = []
    flat_owners: list[int] = []
    for product_index, queries in enumerate(product_query_lists):
        for query in queries:
            if not query.strip():
                continue
            flat_owners.append(product_index)
            flat_queries.append(query)
    if tender_vector_count > 0 and flat_queries:
        try:
            embedded_count = 0
            for start in range(0, len(flat_queries), RETRIEVAL_EMBEDDING_BATCH_SIZE):
                batch_queries = flat_queries[start : start + RETRIEVAL_EMBEDDING_BATCH_SIZE]
                batch_owners = flat_owners[start : start + RETRIEVAL_EMBEDDING_BATCH_SIZE]
                batch_embeddings = embed_texts(batch_queries, query=True)
                for owner, embedding in zip(batch_owners, batch_embeddings, strict=False):
                    product_embeddings[owner].append(embedding)
                embedded_count += len(batch_embeddings)
            logger.info(
                "matcher rematch_user[{}]: embedded {} retrieval queries for {} products",
                user_id, embedded_count, len(products),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "matcher rematch_user[{}]: batched product embedding failed; using Mongo candidates only: {}",
                user_id, exc,
            )

    # ── Φάση 1: candidate discovery + domain firewall (σειριακή, γρήγορη) ──
    from backend.core.geo.regions import tender_passes_region, user_regions

    user_geo_regions = await user_regions(user_id)
    if user_geo_regions:
        logger.info("matcher rematch_user[{}]: geo scope active regions={}", user_id, user_geo_regions)

    triage_queue: list[dict[str, Any]] = []
    for index, product in enumerate(products):
        product_started = time.perf_counter()
        candidate_map = await _mongo_tender_candidates_for_product(
            product, profile_cpv_roots=profile_mongo_prefixes or profile_cpv_roots
        )

        vector_candidate_scores: dict[tuple[str, str], float] = {}
        tender_limit = _retrieval_limit("match_retrieval_top_k_tenders_per_product", TOP_K_TENDERS_PER_PRODUCT)
        if tender_vector_count > 0 and product_embeddings[index]:
            for emb in product_embeddings[index]:
                try:
                    res = tender_coll.query(
                        query_embeddings=[emb],
                        n_results=tender_limit,
                        include=["distances", "metadatas"],
                        where=chroma_where,
                    )
                    metas_row = (res.get("metadatas") or [[]])[0]
                    dists_row = (res.get("distances") or [[]])[0]
                except Exception as e:
                    logger.warning("matcher: chroma tender query failed for {}: {}", product.sku, e)
                    continue
                for meta, dist in zip(metas_row, dists_row, strict=False):
                    source = meta.get("source")
                    source_id = meta.get("source_id")
                    if not source or not source_id:
                        continue
                    key = (str(source), str(source_id))
                    sim = _chroma_distance_to_similarity(dist)
                    if sim > vector_candidate_scores.get(key, 0.0):
                        vector_candidate_scores[key] = sim

        # Load tenders by (source, source_id)
        keys = list(vector_candidate_scores.keys())
        or_q = [{"source": s, "source_id": sid} for (s, sid) in keys if s and sid]
        tenders_by_key: dict[tuple[str, str], Tender] = {}
        if or_q:
            async for d in db.tenders.find({"$or": or_q}):
                try:
                    t = _doc_to_tender(d)
                    if t.status in ("duplicate", "cancelled", "completed"):
                        continue
                    tenders_by_key[(t.source, t.source_id)] = t
                except Exception as e:
                    logger.warning("Bad tender doc {}: {}", d.get("_id"), e)

        for key, sim in vector_candidate_scores.items():
            tender = tenders_by_key.get(key)
            if not tender or tender.id is None:
                continue
            existing = candidate_map.get((tender.source, tender.source_id))
            if existing is None or existing[1] < sim:
                candidate_map[(tender.source, tender.source_id)] = (tender, sim)

        if not candidate_map:
            continue

        discovered_before_domain = len(candidate_map)
        for key, (tender, _similarity) in list(candidate_map.items()):
            # AI-first: το domain firewall ΔΕΝ κάνει βέτο — ο LLM βλέπει το
            # ζεύγος (τα CPV του είναι ήδη στο gate prompt) και κρίνει.
            # Μόνο η ΓΕΩΓΡΑΦΙΚΗ δήλωση του χρήστη μένει βέτο (ρητή εντολή).
            passes_domain, domain_reason = tender_passes_domain_firewall(tender, profile)
            if not passes_domain:
                domain_warned += 1
            if not tender_passes_region(tender.authority_name, user_geo_regions):
                # Γεωγραφικό scope: σίγουρα εκτός δηλωμένων περιφερειών
                domain_filtered += 1
                domain_filter_reasons["outside_geo_scope"] += 1
                candidate_map.pop(key, None)

        if not candidate_map:
            logger.info(
                "matcher rematch_user[{}]: product {}/{} sku={} discovered_candidates={} domain_filtered={} sent_to_llm_gate=0 dt={:.2f}s",
                user_id, index + 1, len(products), product.sku,
                discovered_before_domain, discovered_before_domain,
                time.perf_counter() - product_started,
            )
            continue

        triage_queue.append({
            "index": index,
            "product": product,
            "eligible": list(candidate_map.values()),
            "eligible_after_domain": len(candidate_map),
            "discovered_before_domain": discovered_before_domain,
            "product_started": product_started,
            "triage_used": False,
        })
        await _write_rematch_progress(
            user_id, total=len(products), product_sku=product.sku,
            stage="discovered", matches_persisted=persisted,
            candidates_scored=discovered_before_domain,
        )

    # ── Φάση 2: LLM triage — ΠΑΡΑΛΛΗΛΑ για όλα τα προϊόντα ──────────────
    # (παλιά: σειριακά 35-40s ανά προϊόν → rematch 6.5 λεπτά για 7 SKU.
    # Με semaphore 3 το triage ολοκληρώνεται σε ~1/3 του χρόνου. Ο
    # ταυτόχρονος φόρτος στο DeepSeek περιορίζεται από το semaphore.)
    triage_settings = get_settings()
    triage_sem = asyncio.Semaphore(max(1, int(triage_settings.match_ai_gate_batch_concurrency)))

    async def _triage_one(entry: dict[str, Any]) -> None:
        product = entry["product"]
        eligible = entry["eligible"]
        if not (
            triage_settings.match_triage_enabled
            and len(eligible) >= max(2, int(triage_settings.match_triage_min_candidates))
        ):
            return
        async with triage_sem:
            try:
                rel = await triage_candidates(
                    product=product, tenders=[t for t, _s in eligible]
                )
                kept = [
                    (t, sim) for t, sim in eligible
                    if rel.get(f"{t.source}:{t.source_id}", True)
                ]
                if kept:
                    entry["triage_used"] = True
                    entry["eligible"] = kept
                    logger.info(
                        "matcher rematch_user[{}]: product={} LLM triage kept {}/{} candidates",
                        user_id, product.sku, len(kept), len(eligible),
                    )
                else:
                    logger.warning(
                        "matcher rematch_user[{}]: product={} LLM triage kept 0/{} — keeping all (fail-open)",
                        user_id, product.sku, len(eligible),
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "matcher rematch_user[{}]: product={} LLM triage failed — keeping all: {}",
                    user_id, product.sku, exc,
                )

    if triage_queue:
        await asyncio.gather(*(_triage_one(entry) for entry in triage_queue))

    # ── Φάση 3: ranking + cap + gate queue ───────────────────────────────
    for entry in triage_queue:
        product = entry["product"]
        eligible = entry["eligible"]
        triage_used = entry["triage_used"]
        index = entry["index"]
        discovered_before_domain = entry["discovered_before_domain"]
        product_started = entry["product_started"]

        ranked_candidates = await _rank_tender_candidates_quality(product, eligible)
        scored_candidates: list[tuple[Tender, float, float]] = []
        for tender, embed_sim, rerank_sim in ranked_candidates:
            scored += 1
            scored_candidates.append((tender, embed_sim, rerank_sim))

        scored_candidates.sort(
            key=lambda item: retrieval_score(item[1], item[2]), reverse=True
        )
        if dismissed_pairs:
            before_dismissed = len(scored_candidates)
            scored_candidates = [
                c for c in scored_candidates
                if (str(c[0].id), str(product.id)) not in dismissed_pairs
            ]
            skipped = before_dismissed - len(scored_candidates)
            if skipped:
                logger.info(
                    "matcher rematch_user[{}]: product={} skipped {} dismissed pairs",
                    user_id, product.sku, skipped,
                )
        llm_candidate_limit = max(1, int(get_settings().match_ai_gate_llm_candidates_per_product))
        if triage_used:
            # Το LLM triage έχει ήδη φιλτράρει — αφήνουμε ΟΛΟΥΣ τους
            # relevant στο gate (κάνει chunking μόνο του), με πλαφόν
            # ασφαλείας για extreme περιπτώσεις.
            llm_candidate_limit = min(
                max(llm_candidate_limit, len(scored_candidates)), 128
            )
        if len(scored_candidates) > llm_candidate_limit:
            not_sent_to_llm_cap += len(scored_candidates) - llm_candidate_limit
        cap_dropped = max(0, len(scored_candidates) - llm_candidate_limit)
        scored_candidates = scored_candidates[:llm_candidate_limit]

        # Jina semantic keyword overlap for the shortlist — rescues cross-lingual
        # synonym matches the literal keyword scorer cannot see.
        sem_kw_by_key = await semantic_scorer.score_many(
            product, [tender for tender, _e, _r in scored_candidates]
        )

        pre_gated: list[tuple[Tender, float, float, Any]] = []
        for tender, embed_sim, rerank_sim in scored_candidates:
            sem_kw = sem_kw_by_key.get(f"{tender.source}:{tender.source_id}")
            prelim = score_pair(
                product, tender, embed_sim, rerank_sim,
                ai_confidence=0.0, semantic_keyword=sem_kw,
            )
            pre_gated.append((tender, embed_sim, rerank_sim, prelim))

        logger.info(
            "matcher rematch_user[{}]: product {}/{} sku={} discovered_candidates={} domain_filtered={} eligible_after_domain={} cap_dropped={} sent_to_llm_gate={} dt={:.2f}s",
            user_id, index + 1, len(products), product.sku,
            discovered_before_domain,
            discovered_before_domain - entry["eligible_after_domain"],
            entry["eligible_after_domain"], cap_dropped,
            len(pre_gated), time.perf_counter() - product_started,
        )

        if not pre_gated:
            continue
        pending_by_product.append((product, pre_gated, sem_kw_by_key))

    product_sem = asyncio.Semaphore(max(1, int(get_settings().match_ai_gate_product_concurrency)))

    async def _gate_and_persist_product(
        product: CatalogProduct,
        pre_gated: list[tuple[Tender, float, float, Any]],
        sem_kw_by_key: dict[str, float],
    ) -> tuple[int, int, int, int]:
        local_rejected_ai = 0
        local_accepted_ai = 0
        local_dropped_low_final = 0
        local_persisted = 0
        gates_by_key: dict[str, MatchGateResult] = {}
        settings = get_settings()
        ai_gate_enabled = settings.match_ai_gate_enabled

        # ── Deterministic pre-filter (major speed-up) ──────────────────────
        # With the strict deterministic-support gate active, a candidate whose
        # best-case final score (perfect AI=1.0 verdict) is below the persist
        # threshold can NEVER persist. Skip the expensive LLM gate for those —
        # zero precision loss, eliminates the bulk of off-domain LLM calls.
        if (
            ai_gate_enabled
            and settings.match_ai_gate_prefilter_enabled
            and settings.match_require_deterministic_support
        ):
            kept: list[tuple[Tender, float, float, Any]] = []
            for tender, embed_sim, rerank_sim, prelim in pre_gated:
                if max_final_with_perfect_ai(prelim) >= persist_threshold:
                    kept.append((tender, embed_sim, rerank_sim, prelim))
                else:
                    local_rejected_ai += 1
                    await _drop_rejected_unreviewed_match(product=product, tender=tender)
            if len(kept) != len(pre_gated):
                logger.info(
                    "matcher rematch_user[{}]: product={} deterministic pre-filter kept {}/{} candidates for LLM gate (skipped {} that cannot reach threshold={:.2f})",
                    user_id, product.sku, len(kept), len(pre_gated),
                    len(pre_gated) - len(kept), persist_threshold,
                )
            pre_gated = kept

        if ai_gate_enabled and pre_gated:
            llm_candidates = pre_gated
            try:
                async with product_sem:
                    logger.info(
                        "matcher rematch_user[{}]: product={} sending {}/{} candidates to DeepSeek LLM gate",
                        user_id, product.sku, len(llm_candidates),
                        len(pre_gated),
                    )
                    await _write_rematch_progress(
                        user_id, total=len(products), product_sku=product.sku,
                        stage="gate", matches_persisted=0,
                        candidates_scored=len(llm_candidates),
                    )
                    llm_gates = await evaluate_match_gate_batch(
                        product=product,
                        candidates=[(tender, prelim) for tender, _e, _r, prelim in llm_candidates],
                    )
                    gates_by_key.update(llm_gates)
                    gates_by_key = await _escalate_ambiguous_gates(
                        product=product,
                        candidates=[(tender, prelim) for tender, _e, _r, prelim in llm_candidates],
                        gates_by_key=gates_by_key,
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "matcher rematch_user[{}]: batch AI gate failed for product={}: {}",
                    user_id, product.sku, exc,
                )

        for tender, embed_sim, rerank_sim, _prelim in pre_gated:
            gate = gates_by_key.get(f"{tender.source}:{tender.source_id}")
            if gate is not None and not gate.accepted:
                local_rejected_ai += 1
                logger.info(
                    "matcher rematch_user[{}]: rejected by AI gate tender={} product={} decision={} confidence={:.2f}",
                    user_id, tender.source_id, product.sku, gate.decision, gate.confidence,
                )
                # Technical error (timeout/429/parse) → confidence 0 — ΔΕΝ
                # διαγράφουμε υπάρχοντα matches (flaky DeepSeek δεν πρέπει
                # να αδειάζει το inbox του πελάτη).
                if gate.confidence > 0.0:
                    await _drop_rejected_unreviewed_match(product=product, tender=tender)
                continue
            if ai_gate_enabled and gate is None:
                local_rejected_ai += 1
                continue
            local_accepted_ai += 1
            ai_conf = float(gate.confidence) if gate is not None else 0.0
            final_breakdown = score_pair(
                product, tender, embed_sim, rerank_sim, ai_confidence=ai_conf,
                semantic_keyword=sem_kw_by_key.get(f"{tender.source}:{tender.source_id}"),
            )
            should_persist, final_score = _resolve_final_for_persist(
                final_breakdown=final_breakdown,
                ai_conf=ai_conf,
                persist_threshold=persist_threshold,
                ai_gate_enabled=ai_gate_enabled,
            )
            if not should_persist:
                local_dropped_low_final += 1
                logger.info(
                    "matcher rematch_user[{}]: AI accepted but deterministic score BELOW threshold tender={} product={} final={:.2f} threshold={:.2f} (embed={:.2f} rerank={:.2f} cpv={:.2f} kw={:.2f} ai={:.2f})",
                    user_id, tender.source_id, product.sku,
                    final_breakdown.final, persist_threshold,
                    embed_sim, rerank_sim, final_breakdown.cpv, final_breakdown.keyword, ai_conf,
                )
                await _drop_rejected_unreviewed_match(product=product, tender=tender)
                continue
            final_breakdown.final = final_score
            match = _build_match(
                product=product, tender=tender, breakdown=final_breakdown, gate=gate
            )
            radar = await _expiry_radar_hits(tender)
            if radar:
                match.expiry_radar_hits = radar
            await match_repo.upsert_match(match)
            local_persisted += 1

            # ── Πράκτορας πελάτη: event «νέο match» (ντετερμινιστικό) ──
            # Ο πράκτορας δεν ρωτάει — ειδοποιεί μόνο όταν υπάρχει κάτι.
            try:
                from backend.core.agent import agent_events

                await agent_events.ensure_indexes()
                await agent_events.create_event(
                    user_id=user_id,
                    kind="new_match",
                    level="observation",
                    text=(
                        f"🎯 Νέος διαγωνισμός για το {product.sku}: "
                        f"«{(tender.title or '')[:80]}» — score "
                        f"{round(final_breakdown.final * 100)}%."
                    ),
                    evidence=[{"type": "adam", "ref": tender.source_id or ""}],
                    tender_id=tender.id,
                    match_id=match.id,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("agent event new_match failed for {}: {}", product.sku, exc)
        await _write_rematch_progress(
            user_id, total=len(products), product_sku=product.sku,
            stage="persisted", matches_persisted=local_persisted,
            candidates_scored=len(pre_gated),
        )
        return local_rejected_ai, local_accepted_ai, local_dropped_low_final, local_persisted

    if pending_by_product:
        for rej, acc, low_final, saved in await asyncio.gather(
            *(
                _gate_and_persist_product(product, pairs, sem_kw)
                for product, pairs, sem_kw in pending_by_product
            )
        ):
            rejected_ai += rej
            accepted_ai += acc
            dropped_low_final += low_final
            persisted += saved

    logger.info(
        "matcher rematch_user[{}]: products={} scored={} geo_filtered={} geo_reasons={} domain_warned={} not_sent_to_llm_cap={} ai_rejected={} ai_accepted={} dropped_low_final={} persisted={} (threshold={:.2f})",
        user_id, len(products), scored, domain_filtered, dict(domain_filter_reasons), domain_warned, not_sent_to_llm_cap,
        rejected_ai, accepted_ai, dropped_low_final, persisted, persist_threshold,
    )

    # ── Reconciliation ───────────────────────────────────────────────────────
    # Matches που το tender τους έχει ΑΠΟΔΕΙΞΗ ότι είναι εκτός του νέου
    # domain scope (CPV disjoint) ή εκτός των δηλωμένων περιφερειών —
    # διαγράφονται ΜΟΝΟ αν ο χρήστης δεν τα έχει δει/κρίνει (unreviewed).
    # Ποτέ εικασία: μόνο τεκμηριωμένη ασχετότητα, ποτέ αλλαγή δικών του
    # αποφάσεων (interested/drafted/...).
    if scope.roots:
        try:
            reconciled = 0
            async for m in db.matches.find(
                {"user_id": user_id, "user_status": "new"},
                {"tender_id": 1, "product_id": 1},
            ):
                tdoc = await db.tenders.find_one(
                    {"_id": m.get("tender_id")}, {"cpv_codes": 1, "authority_name": 1})
                if not tdoc:
                    continue
                tcpv = {(c or "")[:2] for c in (tdoc.get("cpv_codes") or [])}
                out_of_scope = bool(tcpv) and tcpv.isdisjoint(scope.roots)
                out_of_geo = bool(user_geo_regions) and not tender_passes_region(
                    tdoc.get("authority_name"), user_geo_regions)
                if out_of_scope or out_of_geo:
                    reconciled += await match_repo.delete_unreviewed_pair(
                        user_id, m["tender_id"], m["product_id"])
            if reconciled:
                logger.info(
                    "matcher rematch_user[{}]: reconciliation removed {} unreviewed out-of-scope matches",
                    user_id, reconciled)
        except Exception as exc:  # noqa: BLE001
            logger.warning("matcher rematch_user[{}]: reconciliation failed: {}", user_id, exc)

    return {
        "products": len(products),
        "candidates_scored": scored,
        "domain_filtered": domain_filtered,
        "matches_persisted": persisted,
    }


# ── Query text builders ─────────────────────────────────────────────────────
def _tender_query_text(t: Tender) -> str:
    parts: list[str] = [t.title or ""]
    if t.description and t.description != t.title:
        parts.append(t.description)
    if t.enriched_text:
        parts.append(t.enriched_text)
    if t.items:
        for it in t.items:
            if it.description:
                parts.append(it.description)
    extra = t.extra_metadata or {}
    for key in ("supply_category", "title_description", "summary"):
        v = extra.get(key)
        if v:
            parts.append(str(v))
    if t.cpv_codes:
        parts.append("CPV: " + " ".join(t.cpv_codes))
    return "\n".join(p for p in parts if p)


def _tender_retrieval_queries(tender: Tender) -> list[str]:
    limit = _retrieval_limit("match_retrieval_queries_per_item", 4)
    item_text = "\n".join(
        item.description for item in tender.items[:40] if item.description
    )
    extra = tender.extra_metadata or {}
    metadata_text = "\n".join(
        str(extra.get(key) or "")
        for key in ("supply_category", "title_description", "summary", "award_criterion")
        if extra.get(key)
    )
    cpv_text = "CPV: " + " ".join(tender.cpv_codes or []) if tender.cpv_codes else ""
    return _dedupe_queries(
        [
            _tender_query_text(tender),
            "\n".join(p for p in [tender.title, tender.description, item_text] if p),
            "\n".join(p for p in [item_text, metadata_text] if p),
            "\n".join(p for p in [tender.title, cpv_text, metadata_text] if p),
        ],
        limit=limit,
    )


def _product_query_text(p: CatalogProduct) -> str:
    parts = [
        p.name,
        p.category or "",
        p.manufacturer or "",
        p.description,
        " ".join(p.effective_synonyms),
        p.technical_specs,
    ]
    return "\n".join(s for s in parts if s)


def _product_retrieval_queries(product: CatalogProduct) -> list[str]:
    limit = _retrieval_limit("match_retrieval_queries_per_item", 4)
    synonym_text = " ".join([*product.effective_synonyms, *product.ai_generated_keywords[:30]])
    cpv_text = "CPV: " + " ".join(product.ai_generated_cpv or []) if product.ai_generated_cpv else ""
    knowledge_text = "\n".join(
        f"{key}: {value}" for key, value in (product.knowledge_attributes or {}).items()
    )
    return _dedupe_queries(
        [
            _product_query_text(product),
            "\n".join(p for p in [product.name, product.manufacturer, product.category, product.description] if p),
            "\n".join(p for p in [product.name, synonym_text, product.technical_specs] if p),
            "\n".join(p for p in [product.name, cpv_text, product.knowledge_summary, knowledge_text] if p),
        ],
        limit=limit,
    )


def _rerank_product_candidates(
    query_text: str,
    candidates: list[tuple[CatalogProduct, float]],
) -> list[tuple[CatalogProduct, float, float]]:
    """Returns triples (product, embed_similarity, rerank_similarity).

    When the reranker fails or there's only one candidate, ``rerank_similarity``
    is set equal to ``embed_similarity`` so the engine's 0.4*rerank weight
    degrades gracefully instead of zeroing out.
    """
    if len(candidates) <= 1:
        return [(item, sim, sim) for item, sim in candidates]
    try:
        ranked = rerank(
            query=_for_rerank_query(query_text),
            documents=[_for_rerank_document(_product_query_text(product)) for product, _similarity in candidates],
            top_n=len(candidates),
        )
    except Exception as exc:
        logger.warning("matcher: Jina product rerank failed — keeping Chroma order: {}", exc)
        return [(item, sim, sim) for item, sim in candidates]
    return _apply_rerank_scores(candidates, ranked)


def _rerank_tender_candidates(
    query_text: str,
    candidates: list[tuple[Tender, float]],
) -> list[tuple[Tender, float, float]]:
    if len(candidates) <= 1:
        return [(item, sim, sim) for item, sim in candidates]
    try:
        ranked = rerank(
            query=_for_rerank_query(query_text),
            documents=[_for_rerank_document(_tender_query_text(tender)) for tender, _similarity in candidates],
            top_n=len(candidates),
        )
    except Exception as exc:
        logger.warning("matcher: Jina tender rerank failed — keeping hybrid order: {}", exc)
        return [(item, sim, sim) for item, sim in candidates]
    return _apply_rerank_scores(candidates, ranked)


def _rank_tender_candidates_fast(
    product: CatalogProduct,
    candidates: list[tuple[Tender, float]],
) -> list[tuple[Tender, float, float]]:
    """Local, network-free ranker for bulk rematch.

    Chroma/Mongo already produced the candidate set. For rematch we avoid Jina
    rerank latency and let the batched AI gate make the final semantic decision.
    ``rerank`` falls back to the retrieval prior so final scoring remains stable.
    """
    ranked: list[tuple[Tender, float, float, float]] = []
    for tender, embed_sim in candidates:
        keyword, _matched = keyword_score(product, tender)
        local_rank = 0.65 * float(embed_sim) + 0.35 * keyword
        ranked.append((tender, embed_sim, embed_sim, local_rank))
    ranked.sort(key=lambda item: item[3], reverse=True)
    return [(tender, embed_sim, rerank_sim) for tender, embed_sim, rerank_sim, _rank in ranked]


async def _rank_tender_candidates_quality(
    product: CatalogProduct,
    candidates: list[tuple[Tender, float]],
) -> list[tuple[Tender, float, float]]:
    local_ranked = _rank_tender_candidates_fast(product, candidates)
    rerank_limit = _retrieval_limit("match_jina_rerank_candidates_per_product", 90)
    rerank_pool = [(tender, embed_sim) for tender, embed_sim, _rerank_sim in local_ranked[:rerank_limit]]
    if len(rerank_pool) <= 1:
        return local_ranked
    try:
        reranked = await asyncio.to_thread(
            _rerank_tender_candidates, _product_query_text(product), rerank_pool
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("matcher: Jina tender quality rerank failed — using local rank: {}", exc)
        return local_ranked
    return reranked + local_ranked[rerank_limit:]


def _apply_rerank_scores(
    candidates: list[tuple[Any, float]],
    ranked: list[Any],
) -> list[tuple[Any, float, float]]:
    """Merge Jina rerank scores into the candidate list as a third element.

    Returns triples ``(item, embed_sim, rerank_sim)``. The Chroma similarity
    is preserved untouched so the engine can weight embed and rerank
    independently. When rerank does not return an entry for a candidate,
    its rerank_sim falls back to the embed_sim.
    """
    if not ranked:
        return [(item, sim, sim) for item, sim in candidates]
    rerank_by_idx: dict[int, float] = {}
    for result in ranked:
        if result.index < 0 or result.index >= len(candidates):
            continue
        rerank_by_idx[result.index] = max(0.0, min(1.0, float(result.relevance_score)))
    out: list[tuple[Any, float, float]] = []
    # Preserve rerank ordering first, then append unranked candidates
    used: set[int] = set()
    for result in ranked:
        if result.index < 0 or result.index >= len(candidates) or result.index in used:
            continue
        item, embed_sim = candidates[result.index]
        out.append((item, embed_sim, rerank_by_idx.get(result.index, embed_sim)))
        used.add(result.index)
    for index, (item, embed_sim) in enumerate(candidates):
        if index not in used:
            out.append((item, embed_sim, embed_sim))
    return out
