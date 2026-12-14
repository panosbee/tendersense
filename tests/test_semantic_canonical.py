"""Tests — entity canonicalization (Phase 3, deterministic)."""
from __future__ import annotations

from backend.core.semantic.canonical import (
    canonical_for,
    canonical_key,
    canonicalize_rules_fingerprint,
    cluster_orgs,
    is_generic_org,
    resolve_against_registry,
    same_entity,
)
from backend.core.semantic.rules import is_blocked


def test_abbreviation_expansion_matches_full_name() -> None:
    a = canonical_key("organization", "Γ.Ν. Άρτας")
    b = canonical_key("organization", "Γενικό Νοσοκομείο Άρτας")
    assert a == b == "γενικο νοσοκομειο αρτας"


def test_inflected_variant_matches_via_stems() -> None:
    full = canonical_key("organization", "Γενικό Νοσοκομείο Άρτας")
    frag = canonical_key("organization", "Νοσοκομείου Άρτας")
    assert same_entity("organization", frag, full) is True


def test_legal_forms_stripped() -> None:
    key = canonical_key("organization", "ΤΕΧΝΟΛΟΓΙΑ ΣΥΣΤΗΜΑΤΩΝ ΑΝΩΝΥΜΗ ΕΤΑΙΡΕΙΑ Α.Ε.")
    assert key == "τεχνολογια συστηματων"


def test_different_orgs_do_not_merge() -> None:
    a = canonical_key("organization", "Δήμος Αθηναίων")
    b = canonical_key("organization", "Περιφέρεια Αττικής")
    assert same_entity("organization", a, b) is False


def test_registry_match_prefers_official_name() -> None:
    registry = {"γενικο νοσοκομειο αρτας": "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΡΤΑΣ"}
    match = resolve_against_registry("organization", "Γ.Ν. Άρτας", registry)
    assert match is not None
    key, official, method = match
    assert key == "γενικο νοσοκομειο αρτας"
    assert official == "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΡΤΑΣ"
    assert method == "registry_exact"


def test_canonical_for_falls_back_to_normalized() -> None:
    out = canonical_for("technology", "SIEM")
    assert out["canonical_key"] == "siem"
    assert out["method"] == "normalized"


def test_generic_org_detection() -> None:
    assert is_generic_org("ελληνικη δημοκρατια") is True
    assert is_generic_org("τμημα προμηθειων") is True
    assert is_generic_org("νοσοκομειου") is True          # μεμονωμένο τεμάχιο
    assert is_generic_org("γενικο νοσοκομειο αρτας") is False
    assert is_generic_org("δημος αθηναιων") is False


def test_cluster_orgs_merges_variants_with_registry() -> None:
    items = [
        ("γενικο νοσοκομειο αρτας", "Γενικό Νοσοκομείο Άρτας", 10),
        ("νοσοκομειου αρτας", "Νοσοκομείου Άρτας", 3),
        ("δημος αθηναιων", "Δήμος Αθηναίων", 8),
    ]
    registry = {"γενικο νοσοκομειο αρτας": "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΡΤΑΣ"}
    out = cluster_orgs(items, registry)
    h1 = out["γενικο νοσοκομειο αρτας"]
    h2 = out["νοσοκομειου αρτας"]
    assert h1[0] == h2[0] == "γενικο νοσοκομειο αρτας"
    assert h1[1] == h2[1] == "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΡΤΑΣ"
    assert h1[2] == "registry"
    # Ο δήμος μένει ξεχωριστός, με method "cluster" και display του πιο συχνού
    d = out["δημος αθηναιων"]
    assert d[0] == "δημος αθηναιων"
    assert d[1] == "Δήμος Αθηναίων"
    assert d[2] == "cluster"


def test_is_meaningful_type_aware_quarantine() -> None:
    from backend.core.semantic.canonical import is_meaningful

    assert is_meaningful("standard", "iso 9001") is True
    assert is_meaningful("standard", "τεχνικων προδιαγραφων") is False
    assert is_meaningful("regulation", "ν. 4412/2016") is True
    assert is_meaningful("regulation", "οδηγιες 2014/24/εε") is True
    assert is_meaningful("regulation", "κωδικο προσβασης") is False
    assert is_meaningful("certification", "γενικο πιστοποιητικο γεμη") is True
    assert is_meaningful("certification", "κωδικο προσβασης") is False
    assert is_meaningful("funding program", "αττικη 2021-2027") is True
    assert is_meaningful("funding program", " καποιο κειμενο ") is False
    assert is_meaningful("funding program", "προγραμματικη περιοδο 2021-2027") is False
    assert is_meaningful("funding program", "χρηματοδοτικα προγραμματα") is False
    assert is_meaningful("funding program", "εσπα 2021-2027") is True
    assert is_meaningful("funding program", "ταμειο συνοχης") is True
    assert is_blocked("funding program", "προγραμμα διαυγεια") is True
    assert is_blocked("funding program", "προγραμμα καλλικρατης") is True
    assert is_blocked("funding program", "προγραμματικης συμβασης") is True
    assert is_blocked("funding program", "κτιριολογικο προγραμμα") is True
    assert is_blocked("funding program", "προγραμμα software assurance - sa") is True
    assert is_blocked("funding program", "προγραμμα διαχειρισης αδεσποτων ζωων") is True
    assert is_blocked("funding program", "ταμειο") is True
    assert is_blocked("funding program", "υποπρογραμμα α") is True
    assert is_blocked("funding program", "προγραμμα 2026") is True
    assert is_blocked("service", "κουστουμια") is True
    assert is_blocked("service", "προμηθεια υλικων") is True
    assert is_blocked("service", "προμηθεια υπηρεσιων φυλαξης") is False
    assert is_blocked("service", "συμβασης") is True
    assert is_blocked("funding program", "εσπα 2021-2027") is False
    assert is_meaningful("technology", "siem") is True
    assert is_meaningful("technology", "tetra") is True
    assert is_meaningful("technology", "javascript") is True
    assert is_meaningful("technology", "συστηματος") is False
    assert is_meaningful("technology", "social media") is False
    assert is_meaningful("technology", "dnase") is False
    assert is_meaningful("technology", "πληροφοριακα συστηματα") is False
    assert is_meaningful("service", "υπηρεσιες") is False


def test_cluster_orgs_merges_abbreviation_variant() -> None:
    items = [
        ("γενικο νοσοκομειο αρτας", "Γενικό Νοσοκομείο Άρτας", 10),
        ("γ.ν. αρτας", "Γ.Ν. Άρτας", 4),
    ]
    out = cluster_orgs(items, {})
    assert out["γ.ν. αρτας"][0] == out["γενικο νοσοκομειο αρτας"][0]


def test_fingerprint_is_stable() -> None:
    assert canonicalize_rules_fingerprint() == canonicalize_rules_fingerprint()
    assert len(canonicalize_rules_fingerprint()) == 40
