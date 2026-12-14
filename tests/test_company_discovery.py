"""Tests: Company Discovery — pure helpers (χωρίς δίκτυο/DB)."""
from __future__ import annotations

from backend.core.company_bi.discovery import (
    best_query_name,
    build_queries,
    parse_facts,
)


def test_best_query_name_prefers_short_title() -> None:
    # Ο διακριτικός τίτλος του ΓΕΜΗ κερδίζει το τεράστιο όνομα.
    doc = {
        "name": "NOVA INFORMATION AND COMMUNICATION TECHNOLOGIES ΑΝΩΝΥΜΗ ΕΤΑΙΡΕΙΑ",
        "titles": ["NOVA ICT"],
    }
    assert best_query_name(doc) == "NOVA ICT"


def test_best_query_name_strips_legal_forms() -> None:
    doc = {
        "name": "ΛΥΣΕΙΣ ΠΛΗΡΟΦΟΡΙΚΗΣ Ι.Κ.Ε",
        "titles": [],
    }
    assert "Ι.Κ.Ε" not in best_query_name(doc)
    assert best_query_name({"name": "", "titles": []}) == ""
    # μεγάλο title απορρίπτεται → fallback στο κομμένο όνομα
    long_title = "X" * 60
    doc2 = {
        "name": "ΑΛΦΑ ΠΛΗΡΟΦΟΡΙΚΗ ΑΝΩΝΥΜΗ ΕΤΑΙΡΕΙΑ",
        "titles": [long_title],
    }
    out = best_query_name(doc2)
    assert len(out) <= 40
    assert "ΑΝΩΝΥΜΗ" not in out


def test_build_queries() -> None:
    qs = build_queries("NOVA ICT Α.Ε.")
    assert len(qs) == 3
    assert all("NOVA ICT" in q for q in qs)
    assert any("ISO" in q for q in qs)
    assert build_queries("") == []
    assert build_queries("   ") == []


def test_parse_facts_clean() -> None:
    d = {
        "sector": "  πληροφορική ",
        "size_note": "μεγάλη — 300+ εργαζόμενοι",
        "revenue_note": "2024: 45 εκ. €",
        "certifications": ["ISO 9001", "", 123, "ISO 27001"],
        "public_projects": ["Gov.gr Messenger", "", None],
        "notes": None,
        "confidence": 0.8,
    }
    f = parse_facts(d)
    assert f["sector"] == "πληροφορική"
    assert f["certifications"] == ["ISO 9001", "123", "ISO 27001"]
    assert f["public_projects"] == ["Gov.gr Messenger"]
    assert f["confidence"] == 0.8
    assert f["notes"] is None


def test_parse_facts_garbage() -> None:
    assert parse_facts(None) == {}
    assert parse_facts("string") == {}
    f = parse_facts({"certifications": "notalist",
                     "public_projects": 5, "confidence": "abc"})
    assert f["certifications"] == []
    assert f["public_projects"] == []
    assert f["confidence"] == 0.0


def test_parse_facts_caps_lengths() -> None:
    f = parse_facts({
        "certifications": [f"cert-{i}" for i in range(30)],
        "public_projects": [f"proj-{i}" for i in range(10)],
        "sector": "x" * 500,
    })
    assert len(f["certifications"]) == 10
    assert len(f["public_projects"]) == 5
    assert len(f["sector"]) == 300
