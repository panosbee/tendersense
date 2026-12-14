"""Tests: Greece 2.0 adapter — parser carry-forward + normalize + registry."""
from __future__ import annotations

from backend.core.investsense.sources.greece_20 import (
    Greece20Adapter,
    parse_recipients_rows,
)

_ROWS = [
    ("Πίνακας Τελικοί Αποδέκτες (FINAL)", None, None, None, None),
    ("A/A", "Φορέας", "ΑΦΜ", "Δράσεις", "Π/Υ ΤΑΑ (σε €)"),
    ("1", "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ ΚΑΙ ΜΕΤΑΦΟΡΩΝ", "90310533",
     " 16949 - Έξυπνες γέφυρες", 2436136130.52),
    (None, None, None, " 16982 - Οργανωτική μεταρρύθμιση", None),
    (None, None, None, " 16628 - Αυτοκινητόδρομος Κεντρικής Ελλάδας", None),
    ("2", "ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ", "996815538",
     " 16568 - Αναβάθμιση νοσοκομείων", 500000000.0),
]


def test_parse_carry_forward():
    items = parse_recipients_rows(_ROWS)
    assert len(items) == 4
    assert items[0]["authority"] == "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ ΚΑΙ ΜΕΤΑΦΟΡΩΝ"
    # carry-forward: το 2ο/3ο item κληρονομούν φορέα+ΑΦΜ+ποσό
    assert items[1]["authority"] == "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ ΚΑΙ ΜΕΤΑΦΟΡΩΝ"
    assert items[2]["vat"] == "90310533"
    assert items[2]["budget"] == 2436136130.52
    # νέος φορέας αλλάζει το carry
    assert items[3]["authority"] == "ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ"
    assert items[3]["budget"] == 500000000.0


def test_parse_skips_header_and_title():
    items = parse_recipients_rows([_ROWS[0], _ROWS[1]])
    assert items == []


def test_normalize_mis_extraction():
    adapter = Greece20Adapter()
    raw = {"action": " 16949 - Έξυπνες γέφυρες",
           "authority": "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ", "vat": "90310533",
           "budget": 2436136130.52}
    sig = adapter.normalize(raw)
    assert sig is not None
    assert sig["source_id"] == "g20-16949"
    assert sig["mis"] == "16949"
    assert sig["title"] == "Έξυπνες γέφυρες"
    assert sig["signal_type"] == "funding_program"
    assert sig["stage"] == "awarded"
    assert sig["budget_eur"] == 2436136130.52
    assert sig["vat"] == "90310533"


def test_parse_groups_same_mis_across_authorities():
    rows = [
        ("A/A", "Φορέας", "ΑΦΜ", "Δράσεις", "Π/Υ ΤΑΑ (σε €)"),
        ("1", "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ", "90310533",
         " 16628 - Αυτοκινητόδρομος Ε-65", 2436136130.52),
        ("2", "ΥΠΟΥΡΓΕΙΟ ΠΟΛΙΤΙΣΜΟΥ", "999999999",
         " 16628 - Αυτοκινητόδρομος Ε-65", 100000.0),
    ]
    items = parse_recipients_rows(rows)
    assert len(items) == 1  # ένα έργο, όχι δύο
    assert items[0]["authorities"] == ["ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ",
                                       "ΥΠΟΥΡΓΕΙΟ ΠΟΛΙΤΙΣΜΟΥ"]


def test_normalize_keeps_authorities_list():
    adapter = Greece20Adapter()
    sig = adapter.normalize({
        "action": " 16628 - Αυτοκινητόδρομος Ε-65",
        "authority": "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ",
        "authorities": ["ΥΠΟΥΡΓΕΙΟ ΠΟΛΙΤΙΣΜΟΥ", "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ"],
        "budget": 2436136130.52,
    })
    assert sig["authorities"] == ["ΥΠΟΥΡΓΕΙΟ ΠΟΛΙΤΙΣΜΟΥ",
                                  "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ"]  # sorted
    assert sig["authority"] == "ΥΠΟΥΡΓΕΙΟ ΥΠΟΔΟΜΩΝ"


def test_normalize_no_mis_fallback():
    adapter = Greece20Adapter()
    sig = adapter.normalize({"action": "Δράση χωρίς κωδικό MIS",
                             "authority": "Φορέας"})
    assert sig is not None
    assert sig["mis"] is None
    assert sig["source_id"].startswith("g20-")


def test_normalize_rejects_short():
    adapter = Greece20Adapter()
    assert adapter.normalize({"action": ""}) is None
    assert adapter.normalize({"action": "123 -"}) is None


def test_greece_20_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert "greece_20" in ADAPTERS
