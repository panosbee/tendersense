"""Tests για το ελαφρύ ελληνικό stemming (greek_morph)."""
from __future__ import annotations

from backend.utils.greek_morph import stem_set, stem_token, stems_match
from backend.utils.greek_text import normalize


def test_printer_family_same_stem():
    stems = {
        stem_token(normalize(w))
        for w in ("εκτυπωτής", "εκτυπωτών", "εκτυπωτές", "εκτυπωτή")
    }
    assert len(stems) == 1
    assert stems.pop().startswith("εκτυπωτ")


def test_consumable_family_same_stem():
    stems = {
        stem_token(normalize(w))
        for w in ("ανταλλακτικό", "ανταλλακτικών", "ανταλλακτικά", "ανταλλακτικές")
    }
    assert len(stems) == 1
    assert stems.pop() == "ανταλλακτ"


def test_service_family_same_stem():
    stems = {
        stem_token(normalize(w))
        for w in ("υπηρεσία", "υπηρεσίες", "υπηρεσιών")
    }
    assert len(stems) == 1
    assert stems.pop() == "υπηρεσ"


def test_procurement_family_same_stem():
    stems = {
        stem_token(normalize(w))
        for w in ("προμήθεια", "προμήθειας", "προμηθειών")
    }
    assert len(stems) == 1
    assert stems.pop() == "προμηθ"


def test_short_words_untouched():
    assert stem_token("και") == "και"
    assert stem_token("για") == "για"
    assert stem_token("") == ""


def test_no_overstemming_across_families():
    a = stem_token(normalize("εκτυπωτής"))
    b = stem_token(normalize("υπηρεσία"))
    c = stem_token(normalize("δοκιμή"))
    assert a != b != c


def test_stem_set_and_match():
    doc = normalize("Προμήθεια αναλωσίμων εκτυπωτών LaserJet")
    query = normalize("ανταλλακτικά εκτυπωτή")
    terms = stem_set(query)
    doc_stems = stem_set(doc)
    assert "εκτυπωτ" in terms and "εκτυπωτ" in doc_stems
    assert stems_match(query, doc) is True
    assert stems_match("καθαριστήριο", "ανταλλακτικό") is False


def test_stem_stability():
    for word in ("συντήρηση", "συντήρησης", "συντηρήσεις"):
        assert stem_token(normalize(word)) == "συντηρ"
