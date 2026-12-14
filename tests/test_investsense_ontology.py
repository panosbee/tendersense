"""Tests: B2G Ontology (pure — norm/index/resolve/seed!)."""
from __future__ import annotations

from backend.core.investsense.ontology import (SEED, _norm, build_alias_index,
                                               resolve_against)


def _concepts():
    return [{"code": code, "label_el": le, "label_en": len_,
             "sector": sector, "aliases": aliases, "related": related}
            for code, le, len_, sector, aliases, related, cpv in SEED]


def test_seed_is_valid_and_unique() -> None:
    codes = [c[0] for c in SEED]
    assert len(codes) == len(set(codes))  # unique codes!
    assert len(SEED) >= 40  # coverage!
    for code, le, len_, sector, aliases, related, cpv in SEED:
        assert len(le) >= 3 and len(len_) >= 3
        assert aliases, f"{code} χωρίς aliases!"
        assert sector in ("IT & Telecom", "Energy", "Construction",
                          "Defense", "Health", "Environment", "Transport",
                          "Digital", "Facilities", "Other")


def test_norm_greek_accents() -> None:
    assert _norm("Κέντρα Δεδομένων") == "κεντρα δεδομενων"
    assert _norm("ΚΥΒΕΡΝΟΑΣΦΑΛΕΙΑ") == "κυβερνοασφαλεια"
    assert _norm("  πολλα   κενα  ") == "πολλα κενα"


def test_resolve_english_aliases() -> None:
    idx = build_alias_index(_concepts())
    out = resolve_against(idx, "Provision of Managed SIEM and data centre")
    codes = [h["code"] for h in out]
    assert "siem" in codes
    assert "data_center" in codes


def test_resolve_greek_aliases() -> None:
    idx = build_alias_index(_concepts())
    out = resolve_against(idx, "Παροχή υπηρεσιών κυβερνοασφάλειας και φύλαξης")
    codes = [h["code"] for h in out]
    assert "cybersecurity" in codes
    assert "security_guards" in codes


def test_resolve_no_false_positive_on_substring() -> None:
    idx = build_alias_index(_concepts())
    # «soc» μέσα σε «social» ΔΕΝ πρέπει να πιάσει!
    out = resolve_against(idx, "social media services")
    assert all(h["code"] != "soc" for h in out)


def test_resolve_dedup_and_limit() -> None:
    idx = build_alias_index(_concepts())
    out = resolve_against(idx, "data center κέντρα δεδομένων datacenter")
    assert sum(1 for h in out if h["code"] == "data_center") == 1  # dedup!
    big = resolve_against(idx, " ".join(c[4][0] for c in SEED), limit=4)
    assert len(big) <= 4


def test_resolve_greek_declension_stem() -> None:
    idx = build_alias_index(_concepts())
    out = resolve_against(idx, "Προμήθεια ιατροτεχνολογικού εξοπλισμού")
    assert "medical_equipment" in [h["code"] for h in out]
    out2 = resolve_against(idx, "ηλεκτρική διασύνδεση Κρήτης")
    assert "grid" in [h["code"] for h in out2]


def test_resolve_no_stem_false_positive() -> None:
    idx = build_alias_index(_concepts())
    out = resolve_against(idx, "νερα ποταμου")
    assert not out


def test_enrich_rows_adds_concepts() -> None:
    from backend.core.investsense.ontology import enrich_rows

    concepts = _concepts()
    idx = build_alias_index(concepts)
    by_code = {c["code"]: c for c in concepts}
    rows = [{"requirement": "Provision of Managed SIEM services"},
            {"requirement": "Άσχετη απαίτηση χωρίς έννοιες"},
            {"other_field": "x"}]
    out = enrich_rows(rows, idx, by_code)
    assert out[0]["concepts"][0]["code"] == "siem"
    assert out[1]["concepts"] == []
    assert "concepts" in out[2]  # πάντα το πεδίο (σταθερό schema!)


def test_stemmed_variants_sigma() -> None:
    from backend.core.investsense.ontology import _stemmed_variants

    # «ιατροτεχνολογικοσ» (normalized!) → stem «ιατροτεχνολογικ»!
    v = _stemmed_variants("ιατροτεχνολογικοσ")
    assert "ιατροτεχνολογικ" in v
    # «νερα» — πολύ μικρό για stem!
    assert _stemmed_variants("νερα") == {"νερα"}


def test_concepts_for_cpv_prefix() -> None:
    from backend.core.investsense.ontology import concepts_for_cpv

    concepts = _concepts()
    # CPV 797130 (νομικές υπηρεσίες?) — δεν υπάρχει άμεσα → ίσως match
    out = concepts_for_cpv(concepts, "30200000")
    assert isinstance(out, list)  # δεν σκάει


def test_enrich_rows_empty_safe() -> None:
    from backend.core.investsense.ontology import enrich_rows

    idx = build_alias_index(_concepts())
    assert enrich_rows([], idx, {}) == []
