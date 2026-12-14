"""Tests — market_graph/companies (pure assembly του έξυπνου γράφου)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.core.market_graph.companies import (
    assemble_company_docs,
    assemble_edge_docs,
    clean_name,
    normalize_vat,
    pick_best_name,
    value_eur,
)
from backend.core.market_graph.quality import (
    EUR_SANE_MAX,
    assess_amount,
)
from backend.core.market_graph.ranks import (
    DECAY_FLOOR,
    decay_weight,
    edge_weight,
    pagerank,
)

NOW = datetime(2026, 10, 15, tzinfo=timezone.utc)


# ── ranks: decay_weight ──────────────────────────────────────────────────


@pytest.mark.parametrize("age,expected", [
    (0.0, 1.0), (730.0, 1.0), (730.5, 0.5), (1826.0, 0.5),
    (1826.5, 0.25), (3653.0, 0.25), (3653.5, 0.1), (8000.0, 0.1),
    (None, 0.1),
])
def test_decay_weight(age, expected):
    assert decay_weight(age) == expected


def test_edge_weight_fallback():
    assert edge_weight({"decayed_eur": 123.0, "n_contracts": 5}) == 123.0
    assert edge_weight({"decayed_eur": 0.0, "n_contracts": 5}) == 5.0
    assert edge_weight({"n_contracts": 3}) == 3.0
    assert edge_weight({}) == 1.0


# ── ranks: pagerank ──────────────────────────────────────────────────────


def test_pagerank_empty():
    assert pagerank([], []) == {}


def test_pagerank_symmetric_equal():
    pr = pagerank(["a", "b"], [("a", "b", 1.0), ("b", "a", 1.0)])
    assert pr["a"] == pytest.approx(0.5, abs=1e-6)
    assert pr["b"] == pytest.approx(0.5, abs=1e-6)
    assert sum(pr.values()) == pytest.approx(1.0, abs=1e-9)


def test_pagerank_star_hub_highest():
    edges = [(f"n{i}", "hub", 1.0) for i in range(5)]
    pr = pagerank(["hub"] + [f"n{i}" for i in range(5)], edges)
    assert max(pr, key=pr.get) == "hub"
    assert sum(pr.values()) == pytest.approx(1.0, abs=1e-9)


def test_pagerank_weight_direction():
    # και τα δύο δέχονται από το a, αλλά το b παίρνει βαρύτερη ακμή
    pr = pagerank(
        ["a", "b", "c"],
        [("a", "b", 10.0), ("a", "c", 1.0), ("b", "a", 1.0), ("c", "a", 1.0)])
    assert pr["b"] > pr["c"]


def test_pagerank_dangling_no_nan():
    pr = pagerank(["a", "b"], [("a", "b", 1.0)])
    assert all(v == v for v in pr.values())  # no NaN
    assert sum(pr.values()) == pytest.approx(1.0, abs=1e-9)


def test_pagerank_symmetric_directed_would_be_flat():
    # Στο directed bipartite ΟΛΕΣ οι εταιρείες ίδιες — το bug που είδαμε.
    nodes = ["a1", "a2", "h1", "h2"]
    edges = [("a1", "h1", 1.0), ("a1", "h2", 1.0), ("a2", "h2", 1.0)]
    d = pagerank(nodes, edges)
    assert d["a1"] == pytest.approx(d["a2"], abs=1e-9)

    # Symmetric: η εταιρεία με περισσότερες/μεγαλύτερες σχέσεις ξεχωρίζει.
    s = pagerank(nodes, edges, symmetric=True)
    assert s["a1"] > s["a2"]
    assert sum(s.values()) == pytest.approx(1.0, abs=1e-9)


# ── assess_amount (data quality) ─────────────────────────────────────────


def test_assess_amount_sane():
    a = assess_amount(5650.0, 5000.0)
    assert a["suspect"] is False and a["kind"] is None and a["note"] is None
    assert a["display_eur"] == 5650.0


def test_assess_amount_boundary_exact_cap_is_sane():
    a = assess_amount(EUR_SANE_MAX)
    assert a["suspect"] is False and a["display_eur"] == EUR_SANE_MAX


def test_assess_amount_placeholder():
    a = assess_amount(111_111_111_111, 25931.38)
    assert a["suspect"] is True
    assert a["kind"] == "placeholder"
    assert a["display_eur"] == 25931.38
    assert "111.111.111.111 €" in a["note"]
    assert "placeholder" in a["note"]
    assert "25.931 €" in a["note"]
    assert a["note"].startswith("⚠️ Το ποσό στην πηγή (ΚΗΜΔΗΣ) φαίνεται λανθασμένο")


def test_assess_amount_over_cap_no_budget():
    a = assess_amount(7_754_292_281)
    assert a["suspect"] is True
    assert a["kind"] == "over_cap"
    assert a["display_eur"] is None
    assert "Δεν υπάρχει αξιόπιστη εναλλακτική αξία στη πηγή." in a["note"]


def test_assess_amount_missing_tcv_uses_budget():
    a = assess_amount(None, 25931.38)
    assert a["suspect"] is False and a["display_eur"] == 25931.38
    a2 = assess_amount(0, None)
    assert a2["suspect"] is False and a2["display_eur"] is None


def test_value_eur_uses_quality_module():
    assert value_eur({"total_cost_without_vat": 111_111_111_111.0,
                      "contract_budget": 29950.35}) == 29950.35
    assert value_eur({"total_cost_without_vat": 111_111_111_111.0}) == 0.0


# ── normalize_vat ────────────────────────────────────────────────────────


def test_normalize_vat_standard():
    assert normalize_vat("094289349") == "094289349"
    assert normalize_vat(" 094289349 ") == "094289349"


def test_normalize_vat_quotes_and_labels():
    assert normalize_vat("'094289349") == "094289349"
    assert normalize_vat("(074435378)") == "074435378"
    assert normalize_vat("(Α.Φ.Μ.: 059537264)") == "059537264"


def test_normalize_vat_zero_pad():
    assert normalize_vat("94289349") == "094289349"
    assert normalize_vat("1234567") == "001234567"


def test_normalize_vat_conservative_leftovers():
    # Πολλαπλά ΑΦΜ, ξένα, σκουπίδια → ως έχουν (ποτέ μαντεψιά)
    assert normalize_vat("095228502, 094327008") == "095228502, 094327008"
    assert normalize_vat("(00357)22496854") == "0035722496854"
    assert normalize_vat("BOSTON SCIENTIFIC ΕΛ") == "BOSTON SCIENTIFIC ΕΛ"
    assert normalize_vat("") == ""
    assert normalize_vat(None) == ""


def test_assemble_companies_merges_vat_variants():
    pairs = [
        _pair("'094289349", "ΔΗΜΟΣ Α", n=2),
        _pair("094289349", "ΔΗΜΟΣ Α", n=1),
        _pair("94289349", "ΔΗΜΟΣ Β", n=4),
    ]
    docs = assemble_company_docs(pairs, {}, now=NOW)
    assert len(docs) == 1
    assert docs[0]["vat"] == "094289349"
    assert docs[0]["n_contracts"] == 7
    assert docs[0]["n_orgs"] == 2


# ── clean_name / pick_best_name ──────────────────────────────────────────


def test_clean_name_collapses_and_caps():
    assert clean_name("  ΔΕΘ-HELEXPO   Α.Ε.  ") == "ΔΕΘ-HELEXPO Α.Ε."
    assert clean_name(None) == ""
    assert len(clean_name("Χ" * 500)) == 160


def test_pick_best_name_empty():
    assert pick_best_name([]) == ("—", [])
    assert pick_best_name([("", 3), ("a", 1)]) == ("—", [])


def test_pick_best_name_count_priority():
    best, aliases = pick_best_name([("ΔΕΘ-HELEXPO", 5), ("ΔΕΘ Helexpo AE", 2)])
    assert best == "ΔΕΘ-HELEXPO"
    assert aliases == ["ΔΕΘ Helexpo AE"]


def test_pick_best_name_case_accent_dedupe():
    best, aliases = pick_best_name([("ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", 5), ("δημος αθηναιων", 3)])
    assert best == "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ"
    assert aliases == []


def test_pick_best_name_tie_prefers_longer():
    best, _ = pick_best_name([("ABC", 2), ("ABC ΕΠΕ", 2)])
    assert best == "ABC ΕΠΕ"


def test_pick_best_name_alias_cap():
    variants = [(f"ΕΤΑΙΡΕΙΑ {i}", 10 - i) for i in range(8)]
    best, aliases = pick_best_name(variants)
    assert best == "ΕΤΑΙΡΕΙΑ 0"
    assert len(aliases) == 5


# ── value_eur ────────────────────────────────────────────────────────────


def test_value_eur_priority():
    assert value_eur({"total_cost_without_vat": 5650.0, "contract_budget": 1}) == 5650.0
    assert value_eur({"total_cost_without_vat": None, "contract_budget": 100.0}) == 100.0
    assert value_eur({"total_cost_without_vat": 0, "contract_budget": 100.0}) == 100.0
    assert value_eur({"total_cost_without_vat": 0, "contract_budget": 0}) == 0.0
    assert value_eur({}) == 0.0


def test_value_eur_sanity_cap():
    # Διεφθαρμένο tcv (303B!) → πέφτει στο sane budget
    assert value_eur({"total_cost_without_vat": 303_170_105_004.0,
                      "contract_budget": 29950.35}) == 29950.35
    # Διεφθαρμένα και τα δύο → 0 (ΠΟΤΕ στο Σ)
    assert value_eur({"total_cost_without_vat": 111_111_111_111.0,
                      "contract_budget": 6e9}) == 0.0
    # Στο όριο ακριβώς → δεκτό
    assert value_eur({"total_cost_without_vat": 5_000_000_000.0}) == 5e9


# ── assemble_company_docs ────────────────────────────────────────────────


def _pair(vat, org, n=1, eur=100.0, first=None, last=None, sample=None):
    return {"vat": vat, "org": org, "n": n, "eur": eur,
            "first": first or NOW, "last": last or NOW, "sample": sample}


def test_assemble_companies_merges_pairs():
    earlier = datetime(2020, 1, 1, tzinfo=timezone.utc)
    pairs = [
        _pair("111", "ΔΗΜΟΣ Α", n=3, eur=300.0, first=earlier),
        _pair("111", "ΔΗΜΟΣ Β", n=2, eur=200.0),
        _pair("222", "ΔΗΜΟΣ Α", n=1, eur=50.0),
    ]
    docs = assemble_company_docs(
        pairs, {"111": [("ΔΕΘ-HELEXPO", 5)]}, now=NOW)
    assert len(docs) == 2
    by_vat = {d["vat"]: d for d in docs}
    c = by_vat["111"]
    assert c["n_contracts"] == 5
    assert c["total_eur"] == 500.0
    assert c["n_orgs"] == 2
    assert c["first_at"] == earlier
    assert c["name"] == "ΔΕΘ-HELEXPO"
    assert c["method"] == "deterministic"
    assert by_vat["222"]["name"] == "—"
    assert by_vat["222"]["n_orgs"] == 1


def test_assemble_companies_name_key_fn():
    docs = assemble_company_docs(
        [_pair("111", "ΔΗΜΟΣ Α")],
        {"111": [("ΔΕΘ-HELEXPO", 5)]},
        now=NOW, key_fn=lambda n: n.lower())
    assert docs[0]["name_key"] == "δεθ-helexpo"


# ── assemble_edge_docs ───────────────────────────────────────────────────


def _key_fn_mock(mapping):
    return lambda raw: mapping.get(raw)


def test_assemble_edges_merges_same_canonical():
    pairs = [
        _pair("111", "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", n=3, eur=300.0, sample="ADAM1"),
        _pair("111", "ΔΗΜΟΥ ΑΘΗΝΑΙΩΝ", n=2, eur=200.0),
    ]
    key_fn = _key_fn_mock({"ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ": "δημοσ αθηναιων",
                           "ΔΗΜΟΥ ΑΘΗΝΑΙΩΝ": "δημοσ αθηναιων"})
    edges, skipped = assemble_edge_docs(
        pairs, now=NOW, name_by_vat={"111": "ΔΕΘ-HELEXPO"},
        org_key_fn=key_fn)
    assert skipped == 0
    assert len(edges) == 1
    e = edges[0]
    assert e["src_key"] == "111"
    assert e["src_label"] == "ΔΕΘ-HELEXPO"
    assert e["dst_key"] == "δημοσ αθηναιων"
    assert e["dst_label"] == "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ"  # πιο συχνό raw
    assert e["relation"] == "AWARDED_TO"
    assert e["n_contracts"] == 5
    assert e["total_eur"] == 500.0
    assert e["sample_adam"] == "ADAM1"
    assert e["method"] == "deterministic"


def test_assemble_edges_registry_label_wins():
    pairs = [_pair("111", "ΓΝ ΑΡΤΑΣ")]
    key_fn = _key_fn_mock({"ΓΝ ΑΡΤΑΣ": "γενικο νοσοκομειο αρτασ"})
    edges, _ = assemble_edge_docs(
        pairs, now=NOW, name_by_vat={"111": "X"},
        org_key_fn=key_fn,
        registry={"γενικο νοσοκομειο αρτασ": "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΡΤΑΣ"})
    assert edges[0]["dst_label"] == "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΡΤΑΣ"


def test_assemble_edges_skips_generic_and_invalid():
    pairs = [
        _pair("111", "ΕΛΛΗΝΙΚΗ ΔΗΜΟΚΡΑΤΙΑ", n=7),
        _pair("111", "ΑΒ", n=1),
        _pair("", "ΔΗΜΟΣ Α", n=1),
        _pair("111", "ΔΗΜΟΣ Α", n=2),
    ]
    key_fn = _key_fn_mock({"ΔΗΜΟΣ Α": "δημοσ α"})
    edges, skipped = assemble_edge_docs(
        pairs, now=NOW, name_by_vat={}, org_key_fn=key_fn)
    assert skipped == 3
    assert len(edges) == 1
    assert edges[0]["n_contracts"] == 2
    assert edges[0]["src_label"] == "111"  # fallback στο vat


# ── n_suspect (data quality) στο γράφο ───────────────────────────────────


def test_assemble_companies_sums_n_suspect():
    pairs = [
        {**_pair("111", "ΔΗΜΟΣ Α", n=3, eur=300.0), "n_suspect": 1},
        _pair("111", "ΔΗΜΟΣ Β", n=2, eur=200.0),
    ]
    docs = assemble_company_docs(pairs, {}, now=NOW)
    assert docs[0]["n_suspect"] == 1


def test_assemble_edges_sums_n_suspect():
    pairs = [
        {**_pair("111", "ΔΗΜΟΣ Α", n=1, eur=100.0), "n_suspect": 1},
        {**_pair("111", "ΔΗΜΟΣ Α", n=1, eur=50.0), "n_suspect": 0},
    ]
    key_fn = _key_fn_mock({"ΔΗΜΟΣ Α": "δημοσ α"})
    edges, _ = assemble_edge_docs(
        pairs, now=NOW, name_by_vat={}, org_key_fn=key_fn)
    assert edges[0]["n_suspect"] == 1


def test_assemble_docs_carry_decayed_eur():
    pairs = [{**_pair("111", "ΔΗΜΟΣ Α", n=2, eur=200.0),
              "decayed_eur": 150.0}]
    docs = assemble_company_docs(pairs, {}, now=NOW)
    assert docs[0]["decayed_eur"] == 150.0
    key_fn = _key_fn_mock({"ΔΗΜΟΣ Α": "δημοσ α"})
    edges, _ = assemble_edge_docs(
        pairs, now=NOW, name_by_vat={}, org_key_fn=key_fn)
    assert edges[0]["decayed_eur"] == 150.0


# ── PARTNERED_WITH / CO_BID_WITH (company↔company) ───────────────────────


def test_contractor_pairs_normalizes_sorts_dedup():
    from backend.core.market_graph.companies import contractor_pairs

    pairs = contractor_pairs([
        {"vat_number": "'094289349"},
        {"vat_number": "94289349"},       # ίδιο μετά normalize
        {"vat_number": "045678900"},
        {"vat_number": None},
        {"vat_number": "123"},            # πολύ μικρό → skip
    ])
    assert pairs == [("045678900", "094289349")]


def test_contractor_pairs_edge_cases():
    from backend.core.market_graph.companies import contractor_pairs

    assert contractor_pairs([{"vat_number": "094289349"}]) == []
    assert contractor_pairs([]) == []
    assert contractor_pairs(None) == []
    assert contractor_pairs([{"vat_number": "111111111"},
                             {"vat_number": "222222222"},
                             {"vat_number": "333333333"}]) == [
        ("111111111", "222222222"), ("111111111", "333333333"),
        ("222222222", "333333333")]


def test_assemble_pair_edges_fields():
    from backend.core.market_graph.companies import (
        RELATION_PARTNERED_WITH,
        assemble_pair_edges,
    )

    rows = {("045678900", "094289349"): {
        "n": 2, "eur": 1000.0, "decayed_eur": 750.0,
        "first": None, "last": None, "sample": "ADAM1"}}
    docs = assemble_pair_edges(
        rows, relation=RELATION_PARTNERED_WITH, now=NOW,
        name_by_vat={"045678900": "ΑΛΦΑ", "094289349": "ΒΗΤΑ"},
        source="kimdis_contracts")
    d = docs[0]
    assert d["src_kind"] == "company" and d["dst_kind"] == "company"
    assert d["relation"] == "PARTNERED_WITH"
    assert d["src_key"] == "045678900" and d["dst_key"] == "094289349"
    assert d["src_label"] == "ΑΛΦΑ" and d["dst_label"] == "ΒΗΤΑ"
    assert d["n_contracts"] == 2 and d["decayed_eur"] == 750.0
    assert d["sample_adam"] == "ADAM1"
    assert d["method"] == "deterministic"


def test_amendment_guard_in_eur_expr():
    """Τροποποιήσεις/εκτελεστικές/παρατάσεις → €0 στα agg (live ΟΤΕ bug!)."""
    import json

    from backend.core.market_graph.build import _eur_expr
    from backend.core.market_graph.companies import AMENDMENT_TITLE_RX

    expr = json.dumps(_eur_expr(), ensure_ascii=False)
    assert "regexMatch" in expr
    assert AMENDMENT_TITLE_RX in expr
    # τα patterns καλύπτουν τα live cases
    assert "ΤΡΟΠΟΠΟΙΗΣ" in AMENDMENT_TITLE_RX
    assert "ΕΚΤΕΛΕΣΤΙΚ" in AMENDMENT_TITLE_RX
    assert "ΠΑΡΑΤΑΣΗ" in AMENDMENT_TITLE_RX


def test_pageranks_includes_company_company_edges():
    from backend.core.market_graph.build import _pageranks

    docs = [
        {"src_kind": "company", "src_key": "111", "dst_kind": "authority",
         "dst_key": "δημοσ α", "decayed_eur": 10.0, "n_contracts": 1},
        {"src_kind": "company", "src_key": "222", "dst_kind": "company",
         "dst_key": "111", "decayed_eur": 5.0, "n_contracts": 1},
    ]
    pr = _pageranks(docs)
    assert set(pr) == {"111", "222"}
    assert pr["111"] > pr["222"]
    # ΜΟΝΟ εταιρείες επιστρέφονται (authorities εξαιρούνται → sum < 1)
    assert 0 < sum(pr.values()) < 1.0


# ── normalize_contract: flag στα νέα syncs ───────────────────────────────


def test_normalize_contract_flags_suspect_amounts():
    from backend.core.crawler.kimdis_opendata import normalize_contract

    doc = normalize_contract({
        "referenceNumber": "X1",
        "totalCostWithoutVAT": 111_111_111_111,
        "contractBudget": 25931.38,
    })
    assert doc.get("value_suspect") is True
    assert "placeholder" in (doc.get("value_note") or "")

    doc2 = normalize_contract({
        "referenceNumber": "X2",
        "totalCostWithoutVAT": 5650.0,
    })
    assert "value_suspect" not in doc2
    assert "value_note" not in doc2
