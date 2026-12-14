"""Tests for the LLM-proposed / deterministic-first link hypotheses."""

from __future__ import annotations

from bson import ObjectId

from backend.core.investsense.link_hypotheses.finders.authority_rotation import (
    _add_peer,
    rank_peers,
)
from backend.core.investsense.link_hypotheses.finders.new_entity_old_network import (
    _build,
    deterministic_overlap,
)
from backend.core.investsense.link_hypotheses.models import (
    address_key,
    domain_of,
    phone_digits,
)


def _target():
    return {
        "vat": "094500001",
        "name": "NEW CLEANING IKE",
        "n_contracts": 3,
        "total_eur": 250_000,
        "gemi": {
            "incorporation_date": "2024-01-15",
            "persons": [
                {"name": "ΓΙΑΝΝΗΣ ΠΑΠΑΔΟΠΟΥΛΟΣ", "role": "ΔΙΑΧΕΙΡΙΣΤΗΣ"},
            ],
        },
    }


def _candidate():
    return {
        "vat": "094000002",
        "name": "BIG CLEANING AE",
        "n_contracts": 300,
        "total_eur": 12_000_000,
        "gemi": {
            "incorporation_date": "2005-01-01",
            "persons": [
                {"name": "ΓΙΑΝΝΗΣ ΠΑΠΑΔΟΠΟΥΛΟΣ", "role": "ΠΡΟΕΔΡΟΣ"},
            ],
        },
    }


def test_overlap_detects_shared_person_and_temporal_signal():
    overlap = deterministic_overlap(
        _target(), _candidate(),
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ",
         "url": "https://new-cleaning.gr"},
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ",
         "url": "https://big-cleaning.gr"},
        [],
    )
    assert overlap["shared_persons"] == ["ΓΙΑΝΝΗΣ ΠΑΠΑΔΟΠΟΥΛΟΣ"]
    assert overlap["shared_address"] is True
    assert overlap["temporal"] is True
    assert overlap["score"] >= 8
    assert any("shared_person" in f for f in overlap["facts"])


def test_overlap_detects_shared_domain_and_ownership_edge():
    overlap = deterministic_overlap(
        _target(), _candidate(),
        {"url": "https://group.gr"},
        {"url": "https://www.group.gr"},
        [{
            "src_key": "094500001",
            "dst_key": "094000002",
            "relation": "SUBSIDIARY_OF",
            "source": "gemi_api",
            "n_contracts": 0,
            "total_eur": 0,
        }],
    )
    assert overlap["shared_domain"] is True
    assert overlap["ownership_edges"]
    assert any("ownership_edge" in f for f in overlap["facts"])


def test_overlap_no_false_link_without_exact_identifiers():
    target = {
        **_target(),
        "gemi": {
            "incorporation_date": "2024-01-15",
            "persons": [{"name": "ΝΙΚΟΣ ΑΛΦΑ", "role": "ΔΙΑΧΕΙΡΙΣΤΗΣ"}],
        },
    }
    candidate = {
        **_candidate(),
        "gemi": {
            "incorporation_date": "2005-01-01",
            "persons": [{"name": "ΜΑΡΙΑ ΒΗΤΑ", "role": "ΠΡΟΕΔΡΟΣ"}],
        },
    }
    overlap = deterministic_overlap(
        target, candidate,
        {"city": "ΑΘΗΝΑ"},
        {"city": "ΑΘΗΝΑ"},
        [],
    )
    assert overlap["score"] == 2  # temporal only, not a link
    assert overlap["has_link"] is False
    assert _build(ObjectId(), target, candidate, overlap, None, []) is None


def test_build_uses_only_deterministic_facts_and_marks_review():
    overlap = deterministic_overlap(
        _target(), _candidate(),
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        [],
    )
    doc = _build(
        ObjectId(), _target(), _candidate(), overlap,
        {
            "is_hypothesis": True,
            "relation": "vehicle",
            "hypothesis": "Πιθανό όχημα της μεγάλης εταιρείας.",
            "why": "Κοινό πρόσωπο και διεύθυνση.",
            "confidence": 0.8,
            "evidence_gaps": ["Πλήρες μετοχολόγιο"],
            "research_queries": ["ΓΕΜΗ μέτοχοι"],
        },
        [],
    )
    assert doc is not None
    assert doc["status"] == "needs_review"
    assert doc["relation"] == "vehicle"
    assert doc["fact_basis"] == overlap["facts"]
    assert doc["verification"]["method"] == "deterministic_exact"
    assert doc["evidence_gaps"] == ["Πλήρες μετοχολόγιο"]


def test_shared_ownership_build_keeps_type_and_tender_context():
    overlap = deterministic_overlap(
        _target(), _candidate(),
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        [],
    )
    doc = _build(
        ObjectId(), _target(), _candidate(), overlap,
        {
            "is_hypothesis": True,
            "relation": "consortium",
            "hypothesis": "Πιθανή κοινοπραξία.",
            "why": "Κοινό πρόσωπο.",
            "confidence": 0.6,
            "evidence_gaps": [],
            "research_queries": [],
        },
        [],
        hypothesis_type="shared_ownership",
        context={"participations": [{
            "source": "contract", "source_id": "24SYMV000001",
            "title": "Σύμβαση καθαριότητας",
        }]},
    )
    assert doc is not None
    assert doc["type"] == "shared_ownership"
    assert doc["relation"] == "consortium"
    assert doc["context"]["participations"][0]["source_id"] == "24SYMV000001"
    assert doc["dedup_key"].startswith("shared_ownership:")


def test_build_keeps_strong_overlap_when_llm_says_unrelated():
    overlap = deterministic_overlap(
        _target(), _candidate(),
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        [],
    )
    doc = _build(
        ObjectId(), _target(), _candidate(), overlap,
        {"is_hypothesis": True, "relation": "unrelated", "confidence": 0.9},
        [],
    )
    assert doc is not None
    assert doc["status"] == "needs_review"
    assert doc["relation"] == "unknown"
    assert doc["fact_basis"] == overlap["facts"]


def test_build_abstains_on_weak_overlap_when_llm_says_unrelated():
    target = {
        **_target(),
        "gemi": {
            "incorporation_date": "2024-01-15",
            "persons": [{"name": "ΝΙΚΟΣ ΑΛΦΑ", "role": "ΔΙΑΧΕΙΡΙΣΤΗΣ"}],
        },
    }
    candidate = {
        **_candidate(),
        "gemi": {
            "incorporation_date": "2005-01-01",
            "persons": [{"name": "ΜΑΡΙΑ ΒΗΤΑ", "role": "ΠΡΟΕΔΡΟΣ"}],
        },
    }
    overlap = deterministic_overlap(
        target, candidate,
        {"city": "ΑΘΗΝΑ"},
        {"city": "ΑΘΗΝΑ"},
        [{
            "src_key": "094500001", "dst_key": "094000002",
            "relation": "CO_BID_WITH", "source": "market_graph_edges",
            "n_contracts": 1, "total_eur": 100,
        }],
    )
    doc = _build(
        ObjectId(), target, candidate, overlap,
        {"is_hypothesis": True, "relation": "unrelated", "confidence": 0.9},
        [],
    )
    assert doc is None


def test_build_drops_known_partner_without_exact_identifier():
    target = {
        **_target(),
        "gemi": {
            "incorporation_date": "2024-01-15",
            "persons": [{"name": "ΝΙΚΟΣ ΑΛΦΑ", "role": "ΔΙΑΧΕΙΡΙΣΤΗΣ"}],
        },
    }
    candidate = {
        **_candidate(),
        "gemi": {
            "incorporation_date": "2005-01-01",
            "persons": [{"name": "ΜΑΡΙΑ ΒΗΤΑ", "role": "ΠΡΟΕΔΡΟΣ"}],
        },
    }
    overlap = deterministic_overlap(
        target, candidate, {"city": "ΑΘΗΝΑ"}, {"city": "ΑΘΗΝΑ"},
        [{
            "src_key": "094500001", "dst_key": "094000002",
            "relation": "PARTNERED_WITH", "source": "market_graph_edges",
            "n_contracts": 27, "total_eur": 1_000_000,
        }],
    )
    doc = _build(
        ObjectId(), target, candidate, overlap,
        {"is_hypothesis": True, "relation": "consortium",
         "confidence": 0.8},
        [],
    )
    assert doc is None


def test_build_without_llm_keeps_strong_overlap_for_review():
    overlap = deterministic_overlap(
        _target(), _candidate(),
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        [],
    )
    doc = _build(ObjectId(), _target(), _candidate(), overlap, None, [])
    assert doc is not None
    assert doc["status"] == "needs_review"
    assert doc["llm"]["used"] is False
    assert doc["confidence"] <= 0.45


def test_authority_rotation_ranks_peers_by_shared_authorities():
    peers = {}
    authority_a = {"key": "a", "label": "ΔΗΜΟΣ Α", "contracts": 2,
                   "total_eur": 1000}
    authority_b = {"key": "b", "label": "ΔΗΜΟΣ Β", "contracts": 1,
                   "total_eur": 500}
    _add_peer(peers, "094500001", authority_a, {
        "src_key": "094000002", "src_label": "BIG CLEANING AE",
        "n_contracts": 2, "total_eur": 600,
    })
    _add_peer(peers, "094500001", authority_b, {
        "src_key": "094000002", "src_label": "BIG CLEANING AE",
        "n_contracts": 1, "total_eur": 200,
    })
    _add_peer(peers, "094500001", authority_a, {
        "src_key": "094000003", "src_label": "SMALL CLEANING IKE",
        "n_contracts": 1, "total_eur": 300,
    })
    _add_peer(peers, "094500001", authority_a, {
        "src_key": "094500001", "src_label": "TARGET",
        "n_contracts": 9, "total_eur": 9000,
    })
    ranked = rank_peers(peers)
    assert [row["vat"] for row in ranked] == ["094000002", "094000003"]
    assert len(peers["094000002"]["authorities"]) == 2
    assert peers["094000002"]["contracts"] == 3


def test_authority_rotation_build_keeps_authority_context():
    overlap = deterministic_overlap(
        _target(), _candidate(),
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"},
        [],
    )
    context = {"authority_rotation": [{
        "key": "a", "label": "ΔΗΜΟΣ Α", "contracts": 2,
        "peer_contracts": 1, "total_eur": 1000, "peer_total_eur": 500,
    }]}
    doc = _build(
        ObjectId(), _target(), _candidate(), overlap,
        {
            "is_hypothesis": True,
            "relation": "revolving_network",
            "hypothesis": "Πιθανό δίκτυο εναλλασσόμενων αναδόχων.",
            "why": "Κοινό πρόσωπο και κοινές αναθέσεις.",
            "confidence": 0.7,
            "evidence_gaps": [],
            "research_queries": [],
        },
        [],
        hypothesis_type="authority_rotation",
        context=context,
    )
    assert doc is not None
    assert doc["type"] == "authority_rotation"
    assert doc["relation"] == "revolving_network"
    assert doc["context"]["authority_rotation"][0]["label"] == "ΔΗΜΟΣ Α"
    assert doc["dedup_key"].startswith("authority_rotation:")


def test_model_helpers_normalize_domain_address_phone():
    assert domain_of("https://www.Example.GR/path") == "example.gr"
    assert domain_of("https://gmail.com/x") == ""
    assert address_key(
        {"street": "ΑΘΗΝΑΣ", "street_number": "10", "city": "ΑΘΗΝΑ"})
    assert phone_digits("+30 210 123 4567") == "2101234567"
