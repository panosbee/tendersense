"""Unit tests for Greek text normalization utilities."""
from __future__ import annotations

from backend.utils.greek_text import keyword_set, normalize, strip_accents


def test_strip_accents():
    assert strip_accents("προμήθεια") == "προμηθεια"
    assert strip_accents("Νοσοκομείο") == "Νοσοκομειο"
    assert strip_accents("Διαύγεια") == "Διαυγεια"


def test_normalize_lowercases_and_strips_punct():
    assert normalize("  Προμήθεια   Μεταγωγέων!!!  ") == "προμηθεια μεταγωγεων"


def test_normalize_keeps_hyphens_and_slashes():
    assert normalize("CPV 32420000-3 / τεμ.") == "cpv 32420000-3 / τεμ"


def test_normalize_diaeresis():
    assert normalize("ϊατρικό ϋλικό") == "ιατρικο υλικο"


def test_keyword_set_min_len():
    tokens = keyword_set("αβ cd abcde", min_len=3)
    assert "abcde" in tokens
    assert "cd" not in tokens
    assert "αβ" not in tokens


def test_normalize_ascii_untouched():
    assert normalize("Cisco Catalyst 9300") == "cisco catalyst 9300"
