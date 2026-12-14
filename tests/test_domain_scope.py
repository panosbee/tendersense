"""DomainScope β€” ΞΌΞ―Ξ± Ο€Ξ·Ξ³Ξ® Ξ±Ξ»Ξ®ΞΈΞµΞΉΞ±Ο‚: manual > policy > detected."""
from __future__ import annotations

from backend.core.ai.domain_scope import build_domain_scope
from backend.models.base import PyObjectId
from backend.models.catalog_profile import (
    DomainPolicyAmbiguousPrefix,
    CatalogProfile,
    DomainPolicy,
)

UID = PyObjectId("507f1f77bcf86cd799439011")


def _profile(**kw) -> CatalogProfile:
    return CatalogProfile(user_id=UID, **kw)


def test_detected_roots_used_when_no_manual_no_policy() -> None:
    p = _profile(cpv_roots=["30", "48"], domain_labels=["it_hardware"],
                 primary_label="it_hardware")
    s = build_domain_scope(p, UID)
    assert s.roots == {"30", "48"}
    assert s.is_ict is True
    assert s.has_manual is False
    assert s.has_policy is False


def test_manual_roots_win() -> None:
    p = _profile(cpv_roots=["30", "48"], manual_cpv_roots=["33"],
                 domain_labels=["it_hardware"], primary_label="it_hardware")
    s = build_domain_scope(p, UID)
    assert s.roots == {"33"}
    assert s.has_manual is True


def test_policy_prefixes_win_over_detected() -> None:
    policy = DomainPolicy(
        target_domain="medical",
        allowed_cpv_prefixes=["33141", "3369"],
        ambiguous_cpv_prefixes=[DomainPolicyAmbiguousPrefix(prefix="3319", confidence=0.7)],
        blocked_cpv_prefixes=[],
        positive_domain_terms=[],
        negative_domain_terms=[],
        confidence=0.9,
    )
    p = _profile(cpv_roots=["30", "48"], domain_labels=["it_hardware"],
                 primary_label="it_hardware", domain_policy=policy)
    s = build_domain_scope(p, UID)
    assert s.has_policy is True
    assert s.roots == {"33"}
    assert "33141" in s.prefixes
    assert "3369" in s.prefixes


def test_it_software_is_ict() -> None:
    p = _profile(cpv_roots=["48", "72"], domain_labels=["it_software"],
                 primary_label="it_software")
    s = build_domain_scope(p, UID)
    assert s.is_ict is True
