"""Unit tests for the hybrid matching engine (deterministic parts)."""
from __future__ import annotations

import pytest

from backend.core.matching.engine import (
    MIN_FINAL_SCORE,
    calibrate_ai_confidence,
    compute_final_score,
    cpv_score,
    keyword_score,
    max_final_with_perfect_ai,
    normalize_semantic,
    retrieval_score,
    score_candidates,
    score_pair,
)
from backend.models.catalog import CatalogProduct
from backend.models.tender import Tender


class TestCpvScore:
    def test_exact_8digit_match_is_1(self):
        score, matched = cpv_score(["32420000-3"], ["32420000-3"])
        assert score == 1.0
        assert matched == ["32420000"]

    def test_six_digit_match_is_075(self):
        score, _ = cpv_score(["32420000-3"], ["324200-3"])
        assert score == 0.75

    def test_four_digit_match_is_05(self):
        score, _ = cpv_score(["32420000-3"], ["3242"])
        assert score == 0.5

    def test_two_digit_match_is_025(self):
        score, _ = cpv_score(["32420000-3"], ["32"])
        assert score == 0.25

    def test_no_match_is_0(self):
        score, _ = cpv_score(["32420000-3"], ["85000000-9"])
        assert score == 0.0

    def test_empty_inputs(self):
        assert cpv_score([], ["32420000-3"]) == (0.0, [])
        assert cpv_score(["32420000-3"], []) == (0.0, [])

    def test_takes_best_of_many(self):
        score, matched = cpv_score(["32420000-3"], ["85", "32420000-3"])
        assert score == 1.0
        assert matched == ["32420000"]


class TestKeywordScore:
    def test_exact_substring(self, product, tender):
        score, matched = keyword_score(product, tender)
        assert score > 0
        assert any("switch" in m for m in matched)

    def test_synonym_phrase_match(self, product, tender):
        tender.title = "Προμήθεια managed switches για δίκτυο"
        tender.description = ""
        score, _ = keyword_score(product, tender)
        assert score > 0

    def test_empty_corpus_returns_zero(self, tender):
        p = CatalogProduct(user_id=product_uid(), sku="X", name="", description="")
        assert keyword_score(p, tender) == (0.0, [])

    def test_empty_tender_text_returns_zero(self, product):
        t = Tender(
            source="manual",
            source_id="empty",
            authority_name="A",
            title="",
            description="",
        )
        assert keyword_score(product, t) == (0.0, [])

    def test_name_boost(self, product, tender):
        tender.title = "Cisco Catalyst 9300 48-Port Switch"
        tender.description = ""
        score, _ = keyword_score(product, tender)
        assert score >= 0.15


def product_uid():
    from backend.models.base import PyObjectId

    return PyObjectId("507f1f77bcf86cd799439011")


class TestSemanticNormalization:
    def test_below_floor_zeroes(self):
        assert normalize_semantic(0.10) == 0.0

    def test_floor_maps_to_zero(self):
        assert normalize_semantic(0.20) == 0.0

    def test_one_maps_to_one(self):
        assert normalize_semantic(1.0) == 1.0

    def test_midpoint_stretches(self):
        assert normalize_semantic(0.60) == pytest.approx(0.5, abs=1e-6)


class TestCalibration:
    def test_high_ai_no_support_is_capped(self):
        capped = calibrate_ai_confidence(
            embed=0.1, rerank=0.1, cpv=0.0, keyword=0.0, ai_confidence=0.95,
        )
        assert capped < 0.95
        assert capped <= 0.25 + 0.20 + 1e-9

    def test_low_ai_untouched(self):
        assert calibrate_ai_confidence(
            embed=0.1, rerank=0.1, cpv=0.0, keyword=0.0, ai_confidence=0.5,
        ) == 0.5

    def test_strong_support_keeps_ai(self):
        assert calibrate_ai_confidence(
            embed=0.9, rerank=0.9, cpv=1.0, keyword=1.0, ai_confidence=0.9,
        ) == 0.9


class TestFinalScore:
    def test_weights_sum_to_one(self):
        final = compute_final_score(1.0, 1.0, 1.0, cpv=1.0, keyword=1.0)
        assert final == pytest.approx(1.0, abs=1e-9)

    def test_zero_everywhere(self):
        assert compute_final_score(0.0, 0.0, 0.0) == 0.0

    def test_ceiling_monotonic(self, product, tender):
        b = score_pair(product, tender, 0.5, 0.6, 0.0)
        ceiling = max_final_with_perfect_ai(b)
        assert ceiling >= b.final
        assert ceiling <= 1.0


class TestRetrievalScore:
    def test_average(self):
        assert retrieval_score(0.4, 0.8) == pytest.approx(0.6)


class TestScorePair:
    def test_rerank_falls_back_to_embed(self, product, tender):
        b = score_pair(product, tender, 0.5, None, 0.0)
        assert b.rerank == pytest.approx(0.5)

    def test_semantic_keyword_never_lowers_literal(self, product, tender):
        product.ai_generated_keywords = ["switch"]
        tender.title = "Cisco Catalyst 9300 48-Port Switch"
        tender.description = ""
        literal = score_pair(product, tender, 0.3, 0.3, 0.0)
        blended = score_pair(product, tender, 0.3, 0.3, 0.0, semantic_keyword=0.0)
        assert blended.keyword == pytest.approx(literal.keyword)


class TestScoreCandidates:
    def test_filters_below_threshold(self, product, tender):
        from backend.core.matching.engine import MatchCandidate

        good = MatchCandidate(product=product, tender=tender, embed_similarity=0.9, rerank_similarity=0.9, ai_confidence=0.9)
        bad_tender = Tender(
            source="manual", source_id="other", authority_name="A",
            title="Καθαρισμός κτιρίων", description="Απορρυπαντικά",
        )
        bad = MatchCandidate(product=product, tender=bad_tender, embed_similarity=0.0, rerank_similarity=0.0, ai_confidence=0.0)
        kept = score_candidates([bad, good], min_score=MIN_FINAL_SCORE)
        assert kept == [good]

class TestConceptScore:
    """Φ1.2 — deterministic concept overlap («πίσω από τις λέξεις»)."""

    def test_shared_ict_sector_positive(self):
        from backend.core.matching.engine import concept_score

        p = CatalogProduct(
            user_id=product_uid(), sku="SVC-1",
            name="Υπηρεσίες ψηφιοποίησης αρχείου",
            description="Σάρωση και διαχείριση εγγράφων",
        )
        t = Tender(
            source="manual", source_id="t1", authority_name="Δήμος",
            title="Ψηφιοποίηση αρχείου Δήμου", description="",
        )
        score, concepts = concept_score(p, t)
        assert score > 0
        assert concepts

    def test_no_shared_concepts_zero(self):
        from backend.core.matching.engine import concept_score

        p = CatalogProduct(user_id=product_uid(), sku="P1", name="Ιατρικά γάντια", description="")
        t = Tender(
            source="manual", source_id="t2", authority_name="Δήμος",
            title="Καθαρισμός κτιρίων", description="",
        )
        score, concepts = concept_score(p, t)
        assert score == 0.0 and concepts == []

    def test_concept_weight_bounds(self):
        from backend.core.matching.engine import compute_final_score

        base = compute_final_score(0.5, 0.5, 0.5, cpv=0.5, keyword=0.3)
        lifted = compute_final_score(0.5, 0.5, 0.5, cpv=0.5, keyword=0.3, concept=0.8)
        assert lifted > base
        ceiling = compute_final_score(1.0, 1.0, 1.0, cpv=1.0, keyword=1.0, concept=1.0)
        assert ceiling == pytest.approx(1.0, abs=1e-9)
