"""Tests — relation extraction (candidate pairs + evidence-locked parsing)."""
from __future__ import annotations

from backend.core.semantic.relations import (
    build_prompt,
    candidate_pairs,
    parse_relations,
)

TEXT = (
    "Ο Δήμος Αθηναίων προκηρύσσει διαγωνισμό για σύστημα SIEM, "
    "προϋπολογισμού 850.000 ευρώ, με χρηματοδότηση από το Ταμείο Ανάκαμψης."
)

ENTS = [
    {"entity_type": "organization", "text": "Δήμος Αθηναίων"},
    {"entity_type": "technology", "text": "SIEM"},
    {"entity_type": "funding program", "text": "Ταμείο Ανάκαμψης"},
    {"entity_type": "date", "text": "15/10/2026"},
]


def test_candidate_pairs_type_constrained() -> None:
    pairs = candidate_pairs(ENTS)
    rels = {(p[0]["entity_type"], p[2], p[1]["entity_type"]) for p in pairs}
    assert ("organization", "PROCURES", "technology") in rels
    # organization × date δεν είναι έγκυρος συνδυασμός για κανέναν κανόνα
    assert not any(p[2] == "EXPIRES_AT" for p in pairs)


def test_build_prompt_contains_entities() -> None:
    system, user = build_prompt(TEXT, ENTS)
    assert "E1" in user and "Δήμος Αθηναίων" in user
    assert "PROCURES" in user
    assert "JSON" in system or "JSON" in user


def test_parse_relations_accepts_valid_with_quote() -> None:
    content = (
        '{"relations":[{"src":"E1","dst":"E2","rel":"PROCURES",'
        '"quote":"Ο Δήμος Αθηναίων προκηρύσσει διαγωνισμό για σύστημα SIEM","confidence":0.9}]}'
    )
    out = parse_relations(content, ENTS, TEXT)
    assert len(out) == 1
    assert out[0]["rel"] == "PROCURES"
    assert out[0]["src"]["normalized"] == "δημος αθηναιων"


def test_parse_relations_requires_quote_in_text() -> None:
    content = (
        '{"relations":[{"src":"E1","dst":"E2","rel":"PROCURES",'
        '"quote":"ψευδές απόσπασμα που δεν υπάρχει","confidence":0.9}]}'
    )
    assert parse_relations(content, ENTS, TEXT) == []


def test_parse_relations_drops_hallucinated_endpoints_and_wrong_types() -> None:
    content = (
        '{"relations":['
        '{"src":"E9","dst":"E2","rel":"PROCURES","quote":"Ο Δήμος Αθηναίων","confidence":0.9},'
        '{"src":"E1","dst":"E4","rel":"PROCURES","quote":"Ο Δήμος Αθηναίων","confidence":0.9},'
        '{"src":"E1","dst":"E2","rel":"EXPIRES_AT","quote":"σύστημα SIEM","confidence":0.9}'
        ']}'
    )
    assert parse_relations(content, ENTS, TEXT) == []


def test_parse_relations_clamps_confidence_and_dedupes() -> None:
    item = ('{"src":"E1","dst":"E2","rel":"SUPPLIES",'
            '"quote":"σύστημα SIEM","confidence":7.5}')
    content = '{"relations":[' + item + "," + item + "]}"
    out = parse_relations(content, ENTS, TEXT)
    assert len(out) == 1
    assert out[0]["confidence"] == 1.0
