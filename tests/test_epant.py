"""Tests: Επιτροπή Ανταγωνισμού adapter — parser + buyer/target."""
from __future__ import annotations

from backend.core.investsense.sources.epant import (
    EpantAdapter,
    parse_items,
    split_parties,
)

_HTML = """
<ul>
<li><a href="/enimerosi/anakoinosi-sygkentroseon/item/3214-apoktisi-elegxou-hig.html">
    Απόκτηση αποκλειστικού ελέγχου από την εταιρεία HIG Capital LLC επί της Ορφεύς Βεϊνόγλου Διεθνής Μεταφορική Ανώνυμη Εταιρεία            </a></li>
<li><a href="/enimerosi/anakoinosi-sygkentroseon/item/3213-jv-tempus-orbit.html">
    Δημιουργία κοινής επιχείρησης (joint venture) μεταξύ των εταιρειών Tempus Holdings 103 SARL και Orbit            </a></li>
<li><a href="/enimerosi/anakoinosi-sygkentroseon/item/3235-nikas-yfantis.html">
    Απόκτηση αποκλειστικού ελέγχου επί της εταιρείας Νίκας από την εταιρεία Υφαντής</a></li>
</ul>
"""


def test_parse_items():
    items = parse_items(_HTML)
    assert len(items) == 3
    assert items[0]["item_id"] == "3214"
    assert "HIG Capital" in items[0]["title"]
    assert items[0]["url"].startswith("https://www.epant.gr/")


def test_buyer_target_direct():
    out = split_parties(
        "Απόκτηση αποκλειστικού ελέγχου από την εταιρεία HIG Capital LLC "
        "επί της Ορφεύς Βεϊνόγλου Διεθνής Μεταφορική Ανώνυμη Εταιρεία")
    assert out["buyer"] == "HIG Capital LLC"
    assert out["target"].startswith("Ορφεύς")


def test_buyer_target_reversed():
    out = split_parties(
        "Απόκτηση αποκλειστικού ελέγχου επί της εταιρείας Νίκας "
        "από την εταιρεία Υφαντής")
    assert out["buyer"] == "Υφαντής"
    assert out["target"] == "Νίκας"


def test_jv_parties():
    out = split_parties(
        "Δημιουργία κοινής επιχείρησης (joint venture) μεταξύ των "
        "εταιρειών Tempus Holdings 103 SARL και Orbit")
    assert "Tempus Holdings" in out.get("parties", "")


def test_normalize_ma_signal():
    adapter = EpantAdapter()
    sig = adapter.normalize({
        "item_id": "3214", "url": "https://www.epant.gr/x",
        "title": "Απόκτηση αποκλειστικού ελέγχου από την εταιρεία "
                 "HIG Capital LLC επί της Ορφεύς Βεϊνόγλου",
    })
    assert sig["signal_type"] == "ma"
    assert sig["stage"] == "announced"
    assert sig["source_id"] == "epant-3214"
    assert sig["buyer"] == "HIG Capital LLC"


def test_normalize_rejects_short():
    adapter = EpantAdapter()
    assert adapter.normalize({"item_id": "1", "title": "Μικρό"}) is None
    assert adapter.normalize(
        {"item_id": "", "title": "Αρκετά μεγάλος τίτλος εδώ"}) is None


def test_epant_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert "epant" in ADAPTERS
    assert len(ADAPTERS) == 10
