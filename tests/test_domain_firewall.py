"""Unit tests for the domain firewall (CPV policy execution)."""
from __future__ import annotations

from backend.core.matching.domain_firewall import (
    chroma_roots_for_profile,
    mongo_prefixes_for_profile,
    tender_passes_domain_firewall,
)
from backend.models.base import PyObjectId
from backend.models.catalog_profile import (
    CatalogProfile,
    DomainPolicy,
    DomainPolicyAmbiguousPrefix,
)
from backend.models.tender import Tender


def _policy(**overrides) -> DomainPolicy:
    base = {
        "target_domain": "ιατρικός εξοπλισμός",
        "allowed_cpv_prefixes": ["33100000"],
        "blocked_cpv_prefixes": ["45000000"],
        "positive_domain_terms": ["αναπνευστήρας", "παρακολούθηση ασθενούς"],
        "negative_domain_terms": ["καθαρισμός κτιρίων"],
        "confidence": 0.9,
    }
    base.update(overrides)
    return DomainPolicy(**base)


def _profile(policy: DomainPolicy) -> CatalogProfile:
    return CatalogProfile(
        user_id=PyObjectId("507f1f77bcf86cd799439011"),
        product_count=10,
        cpv_roots=["33"],
        domain_policy=policy,
    )


def _tender(cpv_codes=None, title="", description="", enriched=""):
    return Tender(
        source="diavgeia",
        source_id="x",
        authority_name="A",
        title=title,
        description=description,
        cpv_codes=cpv_codes or [],
        enriched_text=enriched,
    )


class TestFirewall:
    def test_no_profile_passes(self):
        t = _tender(cpv_codes=["45000000"])
        assert tender_passes_domain_firewall(t, None) == (True, "no_profile")

    def test_empty_profile_passes(self):
        p = CatalogProfile(user_id=PyObjectId("507f1f77bcf86cd799439011"), product_count=0)
        t = _tender(cpv_codes=["45000000"])
        assert tender_passes_domain_firewall(t, p) == (True, "no_profile")

    def test_low_confidence_policy_bypassed(self):
        t = _tender(cpv_codes=["45000000"])
        p = _profile(_policy(confidence=0.1))
        assert tender_passes_domain_firewall(t, p) == (True, "no_domain_policy")

    def test_allowed_cpv_passes(self):
        t = _tender(cpv_codes=["33100000-1"])
        p = _profile(_policy())
        assert tender_passes_domain_firewall(t, p) == (True, "policy_allowed_cpv")

    def test_blocked_cpv_fails(self):
        t = _tender(cpv_codes=["45000000-9"])
        p = _profile(_policy())
        assert tender_passes_domain_firewall(t, p) == (False, "policy_blocked_cpv")

    def test_parent_prefix_with_positive_terms(self):
        t = _tender(cpv_codes=["331"], description="Προμήθεια αναπνευστήρων")
        p = _profile(_policy())
        ok, reason = tender_passes_domain_firewall(t, p)
        assert ok and reason == "policy_parent_cpv"

    def test_parent_prefix_negative_without_positive_fails(self):
        t = _tender(cpv_codes=["331"], description="καθαρισμός κτιρίων")
        p = _profile(_policy())
        ok, reason = tender_passes_domain_firewall(t, p)
        assert not ok and reason == "policy_parent_cpv_negative_terms"

    def test_ambiguous_requires_terms(self):
        policy = _policy(
            allowed_cpv_prefixes=[],
            ambiguous_cpv_prefixes=[
                DomainPolicyAmbiguousPrefix(
                    prefix="33100000", required_terms=["CGM"], excluded_terms=["ακτινολογικό"],
                )
            ],
        )
        p = _profile(policy)
        ok, reason = tender_passes_domain_firewall(
            _tender(cpv_codes=["33100000"], description="Συστήματα CGM"), p,
        )
        assert ok and reason == "policy_ambiguous_required_terms"

    def test_ambiguous_missing_terms_fails(self):
        policy = _policy(
            allowed_cpv_prefixes=[],
            ambiguous_cpv_prefixes=[
                DomainPolicyAmbiguousPrefix(prefix="33100000", required_terms=["CGM"]),
            ],
        )
        p = _profile(policy)
        ok, _ = tender_passes_domain_firewall(
            _tender(cpv_codes=["33100000"], description="Άλλα ιατρικά"), p,
        )
        assert not ok

    def test_ambiguous_excluded_terms_fail(self):
        policy = _policy(
            allowed_cpv_prefixes=[],
            ambiguous_cpv_prefixes=[
                DomainPolicyAmbiguousPrefix(prefix="33100000", excluded_terms=["ακτινολογικό"]),
            ],
        )
        p = _profile(policy)
        ok, reason = tender_passes_domain_firewall(
            _tender(cpv_codes=["33100000"], description="Ακτινολογικός εξοπλισμός"), p,
        )
        assert not ok and reason == "policy_ambiguous_excluded_terms"

    def test_no_cpv_positive_terms_pass(self):
        t = _tender(description="Προμήθεια αναπνευστήρας ΜΕΘ")
        p = _profile(_policy())
        assert tender_passes_domain_firewall(t, p) == (True, "policy_positive_terms_no_cpv")

    def test_no_cpv_no_signal_fails(self):
        t = _tender(description="Διάφορα")
        p = _profile(_policy())
        assert tender_passes_domain_firewall(t, p) == (False, "policy_no_cpv_no_domain_signal")


class TestRoots:
    def test_chroma_roots_from_policy(self):
        p = _profile(_policy(allowed_cpv_prefixes=["33124100"], ambiguous_cpv_prefixes=[]))
        assert chroma_roots_for_profile(p) == ["33"]

    def test_mongo_prefixes_min_3_digits(self):
        p = _profile(_policy(allowed_cpv_prefixes=["33124100", "33124"]))
        assert mongo_prefixes_for_profile(p) == ["33124", "33124100"]

    def test_no_policy_falls_back_to_cpv_roots(self):
        p = CatalogProfile(
            user_id=PyObjectId("507f1f77bcf86cd799439011"),
            product_count=5,
            cpv_roots=["33", "85"],
        )
        assert chroma_roots_for_profile(p) == ["33", "85"]
