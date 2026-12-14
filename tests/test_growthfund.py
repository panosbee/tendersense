"""Tests: Growthfund adapter — stage rules + filter + registry."""
from __future__ import annotations

from backend.core.investsense.sources.growthfund import GrowthfundAdapter

_AIRPORTS = {
    "id": 118488,
    "date": "2026-09-30T17:02:36",
    "link": ("https://growthfund.gr/ekdilosi-endiaferontos-apo-tria-3-"
             "ependytika-schimata-gia-tin-parachorisi-22-perifereiakon-"
             "aerodromion/"),
    "title": {"rendered": ("Εκδήλωση ενδιαφέροντος από τρία (3) επενδυτικά "
                           "σχήματα για την παραχώρηση 22 περιφερειακών "
                           "αεροδρομίων")},
    "excerpt": {"rendered": "<p>Η διαδικασία αξιοποίησης προχωρά.</p>"},
}


def test_airports_signal_market_testing():
    adapter = GrowthfundAdapter()
    sig = adapter.normalize(_AIRPORTS)
    assert sig is not None
    assert sig["signal_type"] == "privatisation"
    assert sig["stage"] == "market_testing"
    assert "αεροδρομίων" in sig["title"]
    assert sig["observed_at"] is not None


def test_awarded_and_tender_rules():
    adapter = GrowthfundAdapter()

    def _sig(title):
        return adapter.normalize({
            "id": 1, "date": "2026-09-01T10:00:00",
            "link": f"https://growthfund.gr/{abs(hash(title))}",
            "title": {"rendered": title}, "excerpt": {"rendered": ""}})

    assert _sig("Υπεγράφη η σύμβαση παραχώρησης της μαρίνας")["stage"] == "awarded"
    assert _sig("Προκήρυξη διαγωνισμού για την αξιοποίηση ακινήτων")["stage"] == "tender"
    assert _sig("Μελέτη σκοπιμότητας για την αξιοποίηση του λιμανιού")["stage"] == "planning"


def test_filter_rejects_irrelevant():
    adapter = GrowthfundAdapter()
    sig = adapter.normalize({
        "id": 2, "date": "2026-09-01T10:00:00",
        "link": "https://growthfund.gr/eortastikes-eyxes/",
        "title": {"rendered": "Χριστουγεννιάτικες ευχές από τη διοίκηση"},
        "excerpt": {"rendered": ""}})
    assert sig is None


def test_all_sources_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert set(ADAPTERS) == {"ppp_unit", "enterprise_greece", "growthfund",
                             "greece_20", "espa", "epant", "admie", "hdbi",
                             "athex", "eprm"}
