"""Tests: geographic intelligence — geocoding λεξικό + aggregation."""
from __future__ import annotations

from backend.core.investsense.geo import aggregate_map, extract_location


def test_greek_genitive_island() -> None:
    loc = extract_location("Ανάπλαση παράκτιου μετώπου Πόθιας Καλύμνου")
    assert loc["location"] == "Κάλυμνος"
    assert loc["precision"] == "city"


def test_city_beats_region() -> None:
    loc = extract_location("ΔΗΜΟΣ ΗΡΑΚΛΕΙΟΥ", "ΠΕΡΙΦΕΡΕΙΑ ΚΡΗΤΗΣ")
    assert loc["location"] == "Ηράκλειο"
    assert loc["region"] == "Κρήτη"


def test_region_only() -> None:
    loc = extract_location("Έργο υποδομών", "ΠΕΡΙΦΕΡΕΙΑ ΝΟΤΙΟΥ ΑΙΓΑΙΟΥ")
    assert loc["location"] == "Νότιο Αιγαίο"
    assert loc["precision"] == "region"


def test_accent_insensitive() -> None:
    loc = extract_location("Φωτοβολταϊκός σταθμός στην Κοζανη")
    assert loc["location"] == "Κοζάνη"


def test_short_key_is_word_bounded() -> None:
    assert extract_location("ΔΗΜΟΣ ΚΩ")["location"] == "Κως"
    assert extract_location("ΤΕΥΧΟΣ ΚΩΔΙΚΟΥ ΕΡΓΟΥ") is None


def test_rodopi_beats_rodos_prefix() -> None:
    loc = extract_location("ΔΗΜΟΣ ΚΟΜΟΤΗΝΗΣ", "ΠΕΡΙΦΕΡΕΙΑ ΑΝΑΤΟΛΙΚΗΣ ΜΑΚΕΔΟΝΙΑΣ ΚΑΙ ΘΡΑΚΗΣ")
    assert loc["location"] == "Κομοτηνή"


def test_no_location() -> None:
    assert extract_location("Ψηφιακές εφαρμογές χωρίς τοποθεσία") is None


def test_aggregate_map_groups_and_samples() -> None:
    signals = [
        {"title": "Έργο στην Καλύμνου", "authority": "", "stage": "planning",
         "budget_eur": 1000, "source": "espa", "source_url": "u1"},
        {"title": "Άλλο έργο Καλύμνου", "authority": "", "stage": "included",
         "budget_eur": 2000.5, "source": "espa", "source_url": "u2"},
        {"title": "Έργο στην Πάτρα", "authority": "", "stage": "planning",
         "budget_eur": 500, "source": "ppp_unit", "source_url": "u3"},
        {"title": "Χωρίς τοποθεσία", "authority": "", "stage": "planning",
         "budget_eur": 999, "source": "x", "source_url": None},
    ]
    out = aggregate_map(signals)
    assert out["total"] == 4 and out["mapped"] == 3 and out["unmapped"] == 1
    by_name = {g["location"]: g for g in out["locations"]}
    kal = by_name["Κάλυμνος"]
    assert kal["count"] == 2
    assert kal["budget_eur"] == 3000.5
    assert kal["stages"] == {"planning": 1, "included": 1}
    assert len(kal["samples"]) == 2
    assert by_name["Πάτρα"]["count"] == 1
    # Ταξινόμηση: μεγαλύτερο count πρώτο.
    assert out["locations"][0]["location"] == "Κάλυμνος"
