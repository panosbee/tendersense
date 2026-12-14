"""Tests: ΑΔΜΗΕ adapter — parser h2, junk skip, normalize."""
from __future__ import annotations

from backend.core.investsense.sources.admie import (
    AdmieAdapter,
    parse_admie_page,
)

_HTML = """
<html><body>
<h2>Διασύνδεση της Κρήτης με την Αττική</h2>
<h2>ΔΙΑΣΥΝΔΕΣΗ ΚΥΚΛΑΔΩΝ Δ΄ΦΑΣΗ</h2>
<h2>Διασύνδεση της Κρήτης με την Αττική</h2>
<h2>Μικρό</h2>
<h2>Ακολουθήστε μας</h2>
<h3>Λογότυπα και οδηγίες χρήσης</h3>
</body></html>
"""


def test_parse_unique_and_clean():
    items = parse_admie_page(_HTML)
    assert len(items) == 2  # unique + skip short/junk
    titles = [i["title"] for i in items]
    assert "Διασύνδεση της Κρήτης με την Αττική" in titles
    assert "Ακολουθήστε μας" not in titles


def test_normalize_signal():
    adapter = AdmieAdapter()
    sig = adapter.normalize({"title": "Διασύνδεση της Κρήτης με την Αττική",
                             "page": "/erga/erga-diasyndeseis"})
    assert sig is not None
    assert sig["signal_type"] == "infrastructure"
    assert sig["stage"] == "planning"
    assert sig["authority"] == "ΑΔΜΗΕ"
    assert sig["source_id"].startswith("admie-")
    assert sig["source_url"].startswith("https://www.admie.gr/erga")


def test_normalize_rejects_short():
    adapter = AdmieAdapter()
    assert adapter.normalize({"title": "Μικρό"}) is None
    assert adapter.normalize({"title": ""}) is None


def test_admie_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert "admie" in ADAPTERS
    assert len(ADAPTERS) == 10
