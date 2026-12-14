"""Tests — semantic rules (pure, χωρίς μοντέλα/DB)."""
from __future__ import annotations

from backend.core.semantic.rules import (
    CPV_DIVISION_SECTORS,
    dedupe_entities,
    extract_amounts,
    extract_cpvs,
    extract_dates,
    infer_sector_from_cpv,
    merge_token_entities,
    normalize_entity,
    parse_greek_amount,
    sanity_filter,
)


def test_parse_greek_amount() -> None:
    assert parse_greek_amount("850.000,00") == 850000.0
    assert parse_greek_amount("1.250.000") == 1250000.0
    assert parse_greek_amount("1234,56") == 1234.56
    assert parse_greek_amount("1,250.75") == 1250.75
    assert parse_greek_amount("500") == 500.0
    assert parse_greek_amount("") is None
    assert parse_greek_amount("abc") is None


def test_extract_amounts_both_sides() -> None:
    text = "Προϋπολογισμός 850.000 ευρώ και κονδύλι € 1.200.000,50 για το έργο."
    found = extract_amounts(text)
    values = sorted(item["value"] for item in found)
    assert 850000.0 in values
    assert 1200000.5 in values


def test_extract_dates_formats() -> None:
    text = "Λήξη 15/10/2026, έναρξη 2026-09-01, παράδοση 3 Νοεμβρίου 2026."
    iso = sorted(item["value"] for item in extract_dates(text))
    assert iso == ["2026-09-01", "2026-10-15", "2026-11-03"]


def test_extract_cpvs_validates_range() -> None:
    found = extract_cpvs("CPV 72267000 και 33141420-0, αλλά και 12345678 άκυρο.")
    codes = {item["value"] for item in found}
    assert "72267000" in codes
    assert "33141420" in codes        # με check digit
    assert "12345678" not in codes    # root 12 δεν είναι έγκυρο CPV root εδώ


def test_normalize_entity() -> None:
    assert normalize_entity("Δήμος Αθηναίων.") == "δημος αθηναιων"
    assert normalize_entity("  ΥΠΟΥΡΓΕΙΟ   ΥΓΕΙΑΣ ") == "υπουργειο υγειας"


def test_merge_token_entities() -> None:
    tokens = [
        {"text": "Δήμος", "label": "organization", "start": 0, "end": 5, "score": 0.9},
        {"text": "Αθηναίων", "label": "organization", "start": 6, "end": 14, "score": 0.8},
        {"text": "SIEM", "label": "technology", "start": 20, "end": 24, "score": 0.7},
    ]
    merged = merge_token_entities(tokens)
    assert len(merged) == 2
    assert merged[0]["text"] == "Δήμος Αθηναίων"
    assert merged[0]["label"] == "organization"
    assert merged[1]["text"] == "SIEM"


def test_dedupe_entities_keeps_better_span() -> None:
    ents = [
        {"text": "SIEM", "label": "technology", "start": 0, "end": 4, "score": 0.5},
        {"text": "SIEM", "label": "technology", "start": 0, "end": 4, "score": 0.8},
    ]
    out = dedupe_entities(ents)
    assert len(out) == 1 and out[0]["score"] == 0.8


def test_sanity_filter_drops_numeric_gliner_noise() -> None:
    ents = [
        {"label": "funding program", "text": "30233000", "source": "gliner"},
        {"label": "technology", "text": "SIEM", "source": "gliner"},
        {"label": "cpv", "text": "72267000", "source": "gliner"},
        {"label": "amount", "text": "850.000 ευρώ", "source": "deterministic"},
        {"label": "funding program", "text": "Ταμείο Ανάκαμψης", "source": "gliner"},
    ]
    out = sanity_filter(ents)
    texts = {e["text"] for e in out}
    assert "30233000" not in texts          # σκέτο νούμερο με semantic label
    assert "72267000" not in texts          # GLiNER cpv — το deterministic αρκεί
    assert "SIEM" in texts
    assert "850.000 ευρώ" in texts
    assert "Ταμείο Ανάκαμψης" in texts


def test_sector_map_covers_all_domains() -> None:
    assert len(CPV_DIVISION_SECTORS) >= 45
    assert infer_sector_from_cpv("09800000-0") == "Ενέργεια & Καύσιμα"
    assert infer_sector_from_cpv("85120000") == "Υγεία & Κοινωνική Μέριμνα"
    assert infer_sector_from_cpv("45200000") == "Κατασκευές & Δομικά Έργα"
    assert infer_sector_from_cpv("15100000") == "Τρόφιμα & Ποτά"
    assert infer_sector_from_cpv("") is None


def test_unescape_html_entities() -> None:
    from backend.core.semantic.rules import unescape_text

    assert unescape_text("&Gamma;&epsilon;&nu;&iota;&kappa;ό") == "Γενικό"
    assert unescape_text("απλό κείμενο") == "απλό κείμενο"
    assert unescape_text(None) == ""


def test_type_blocklist_filters() -> None:
    from backend.core.semantic.rules import TYPE_BLOCKLIST, is_blocked

    assert "ηλεκτρονικη διαδικασια" in TYPE_BLOCKLIST["technology"]
    assert "large" in TYPE_BLOCKLIST["product"]
    # Patterns: ποσότητες/κωδικοί/νομικές αναφορές ως λάθος τύποι
    assert is_blocked("product", "τεμ 1") is True
    assert is_blocked("product", "εα-28931") is True
    assert is_blocked("technology", "ν. 5314/2026") is True
    assert is_blocked("product", "ιατροτεχνολογικα προιοντα") is False
    assert is_blocked("technology", "συστηματα τηλεϊατρικης") is False
