"""Tests για τον Scout (καθαρά functions — χωρίς DB/LLM)."""
from __future__ import annotations

from backend.core.ai.relevance_gate import item_key as gate_item_key
from backend.core.scout.service import CORPUS_TEXT_KEYS, _digest_text, _item_from_doc


def test_item_from_doc_signal_canonical_fields() -> None:
    doc = {
        "ada": "ΡΒΧΡΟΡ1Π-Ξ1Ζ",
        "subject": "ΑΠΟΦΑΣΗ ΕΓΚΡΙΣΗΣ ΣΚΟΠΙΜΟΤΗΤΑΣ — Συντήρηση δικτύου τηλεπικοινωνιών",
        "enriched_text": "Η μελέτη αφορά την αναβάθμιση του δικτύου...",
        "organization": "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ",
        "url": "https://diavgeia.gov.gr/decision/view/ΡΒΧΡΟΡ1Π-Ξ1Ζ",
        "pub_date": "2026-09-20T10:00:00",
    }
    item = _item_from_doc("signal", doc)
    # Ίδιο κλειδί με το radar (ada) — ίδιο fingerprint στο verdict store.
    assert gate_item_key(item) == "ada:ΡΒΧΡΟΡ1Π-Ξ1Ζ"
    assert "Συντήρηση δικτύου" in item["title"]
    assert item["enriched_text"].startswith("Η μελέτη")
    assert item["organization"] == "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ"
    assert item["cpv_codes"] == []
    assert item["url"].startswith("https://diavgeia")
    # Ίδια text_keys με το radar section «signals».
    assert CORPUS_TEXT_KEYS["signal"] == ("subject", "enriched_text", "organization")


def test_item_from_doc_funding_keeps_cpvs_and_guid_for_deliberations() -> None:
    funding = _item_from_doc("funding", {
        "ada": "ΑΔΑ2",
        "subject": "Πρόσκληση ΕΣΠΑ για ψηφιακό μετασχηματισμό",
        "cpv_codes": ["72267000", "48000000"],
        "url": "https://example.org/1",
        "pub_date": "2026-09-19",
    })
    assert funding["cpv_codes"] == ["72267000", "48000000"]
    assert gate_item_key(funding) == "ada:ΑΔΑ2"

    delib = _item_from_doc("deliberation", {
        "guid": "GUID-1", "title": "Διαβούλευση κυβερνοασφάλειας",
        "authority": "ΥΠΟΥΡΓΕΙΟ", "url": "https://eshdis.gr/1",
    })
    assert gate_item_key(delib) == "guid:GUID-1"
    assert delib["authority"] == "ΥΠΟΥΡΓΕΙΟ"

    ted = _item_from_doc("ted", {"publication_number": "123456-2026", "title": "Data center"})
    assert gate_item_key(ted) == "publication_number:123456-2026"


def test_digest_text_contains_items_and_links() -> None:
    items = [
        {"corpus": "signal", "title": "Συντήρηση δικτύου", "ada": "ΑΔΑ1",
         "url": "https://diavgeia.gov.gr/x",
         "relevance": {"score": 0.9, "reason": "τηλεπικοινωνίες"}},
        {"corpus": "ted", "title": "Data center", "publication_number": "2",
         "url": "https://ted.europa.eu/2",
         "relevance": {"score": 0.8, "reason": "υποδομές"}},
    ]
    subject, html, text = _digest_text("Space Hellas", items, "https://tendersense.gr")
    assert "2 νέες" in subject
    assert "Συντήρηση δικτύου" in html and "90%" in html
    assert "https://tendersense.gr/radar" in text
    assert "Data center" in text
