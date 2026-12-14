"""Tests: PPP Unit adapter — parser, stage detection, normalize."""
from __future__ import annotations

from backend.core.investsense.sources.ppp_unit import (
    PPPUnitAdapter,
    _detect_stage,
    parse_ppp_page,
)

_FIXTURE = """
<html><body>
<a href="/el/sdit/anakoinoseis"><h3>Ανακοινώσεις</h3></a>
<a href="https://pppunit.minfin.gov.gr/el/sdit/anakoinoseis/enarxi-tis-diagonistikis-diadikasias-gia-to-neo-antikarkiniko-nosokomio-thessalonikis-me-simpraxi-dimosiou-kai-idiotikou-tomea"><h3>Έναρξη της διαγωνιστικής διαδικασίας για το νέο αντικαρκινικό νοσοκομείο Θεσσαλονίκης μέσω ΣΔΙΤ</h3></a>
<a href="https://pppunit.minfin.gov.gr/el/sdit/anakoinoseis/oloklirothike-i-diadikasia-ipovolis-desmeutikon-prosforon-gia-to-ergo-limnodexameni-chochlakion"><div><h4>Ολοκληρώθηκε η διαδικασία υποβολής δεσμευτικών προσφορών για το έργο Λιμνοδεξαμενή Χοχλακίων</h4></div></a>
<a href="/el/sdit/anakoinoseis/ischiro-ependitiko-endiaferon-gia-tin-kataskeui-ton-fititikon-estion"><h3>Ισχυρό επενδυτικό ενδιαφέρον για την κατασκευή των φοιτητικών εστιών του Πανεπιστημίου Δυτικής Μακεδονίας</h3></a>
<a href="https://pppunit.minfin.gov.gr/el/sdit/erga/dddd"><h3>Γενικό Νοσοκομείο Δράμας</h3></a>
<a href="/el/sdit/erga"><h3>Έργα</h3></a>
<a href="https://minfin.gov.gr/"><h3>Υπουργείο Οικονομικών</h3></a>
</body></html>
"""


def test_parse_extracts_items_with_titles():
    items = parse_ppp_page(_FIXTURE, "announcement")
    titles = [i["title"] for i in items]
    assert len(items) == 4
    assert any("αντικαρκινικό" in t for t in titles)
    assert any("φοιτητικών εστιών" in t for t in titles)
    assert all(i["link"].startswith("https://pppunit.minfin.gov.gr/el/sdit/")
               for i in items)


def test_parse_skips_lists_and_foreign_domains():
    items = parse_ppp_page(_FIXTURE, "announcement")
    links = [i["link"] for i in items]
    assert not any(link.endswith("/anakoinoseis") for link in links)
    assert not any(link.endswith("/erga") for link in links)
    assert not any("minfin.gov.gr/" == link + "/" for link in links)


def test_parse_handles_relative_links():
    html = ('<a href="/el/sdit/anakoinoseis/kapoio-megaloooo-slug"><h3>'
            'Μια αρκετά μεγάλη ανακοίνωση τίτλος</h3></a>')
    items = parse_ppp_page(html, "announcement")
    assert len(items) == 1
    assert items[0]["link"].startswith("https://pppunit.minfin.gov.gr/")


def test_stage_detection():
    assert _detect_stage(
        "Έναρξη της διαγωνιστικής διαδικασίας για το έργο") == "tender"
    assert _detect_stage(
        "Ολοκληρώθηκε η διαδικασία υποβολής δεσμευτικών προσφορών") == "tender"
    assert _detect_stage(
        "Ισχυρό επενδυτικό ενδιαφέρον για την κατασκευή") == "market_testing"
    assert _detect_stage("Ανάθεση του έργου στον ανάδοχο") == "awarded"
    assert _detect_stage("Υπεγράφη η σύμβαση του έργου") == "awarded"
    assert _detect_stage("Κάτι άσχετο εντελώς") == "announced"


def test_normalize_signal_shape():
    adapter = PPPUnitAdapter()
    raw = {
        "title": "Έναρξη της διαγωνιστικής διαδικασίας για το νέο νοσοκομείο",
        "link": "https://pppunit.minfin.gov.gr/el/sdit/anakoinoseis/x",
        "kind": "announcement",
    }
    sig = adapter.normalize(raw)
    assert sig is not None
    assert sig["signal_type"] == "ppp"
    assert sig["stage"] == "tender"
    assert sig["source_id"]
    assert sig["source_url"] == raw["link"]
    assert sig["observed_at"]


def test_normalize_rejects_short():
    adapter = PPPUnitAdapter()
    assert adapter.normalize({"title": "Μικρό", "link": "https://x"}) is None
    assert adapter.normalize({"title": "Αρκετά μεγάλος τίτλος εδώ",
                              "link": ""}) is None


def test_adapter_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert "ppp_unit" in ADAPTERS
