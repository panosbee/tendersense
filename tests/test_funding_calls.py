"""Tests — προσκλήσεις χρηματοδότησης (classification + dedup λογική)."""
from backend.core.crawler.funding_calls import _classify_call_type


def test_classify_call():
    assert _classify_call_type("Πρόσκληση υποβολής προτάσεων ΕΣΠΑ") == "πρόσκληση χρηματοδότησης"
    assert _classify_call_type("Απόφαση ένταξης έργου στο Ταμείο Ανάκαμψης") == "απόφαση ένταξης"
    assert _classify_call_type("Έγκριση προϋπολογισμού") == "άλλο"


def test_classify_call_case_insensitive_accents():
    assert _classify_call_type("προσκληση ΕΣΠΑ 2021 2027") == "πρόσκληση χρηματοδότησης"
    assert _classify_call_type("ΕΝΤΑΞΗ ΕΡΓΟΥ") == "απόφαση ένταξης"
