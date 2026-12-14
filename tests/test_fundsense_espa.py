"""Tests για τον ΕΣΠΑ adapter (SearXNG parser, pure)."""
from __future__ import annotations

from backend.core.fundsense.sources.espa import (
    normalize,
    parse_searx_proclamations,
)

PAYLOAD = {
    "results": [
        {"title": "Ξεκινώ Επιχειρηματικά - ΕΣΠΑ 2021 - 2027",
         "url": "https://www.espa.gr/el/Pages/ProclamationsFS.aspx?item=7228",
         "content": "Ενίσχυση νέων επιχειρήσεων."},
        {"title": "Ίδιο call με slash",
         "url": "https://www.espa.gr/el/Pages/ProclamationsFS.aspx/?item=7228",
         "content": ""},
        {"title": "Πρόσκληση για την εγγραφή σε Κατάλογο παρεχόντων - ΕΣΠΑ",
         "url": "https://www.espa.gr/el/Pages/GGEAFS.aspx?item=190",
         "content": ""},
        {"title": "Πρόσκληση για απόσπαση/μετακίνηση στις ΕΥ",
         "url": "https://www.espa.gr/el/Pages/NewsFS.aspx?item=2044",
         "content": ""},
        {"title": "Προγράμματα - Προσκλήσεις - ΕΣΠΑ 2021 - 2027",
         "url": "https://www.espa.gr/el/pages/Proclamations.aspx",
         "content": ""},
        {"title": "Απόσπαση προσωπικού στο υπουργείο",
         "url": "https://www.espa.gr/el/Pages/ProclamationsFS.aspx?item=9999",
         "content": ""},
    ]
}


def test_parse_keeps_only_call_urls_and_dedupes() -> None:
    rows = parse_searx_proclamations(PAYLOAD)
    keys = sorted(r["item"] for r in rows)
    assert keys == ["190", "7228"]
    by_key = {r["item"]: r for r in rows}
    assert by_key["7228"]["link"].endswith("ProclamationsFS.aspx?item=7228")
    assert by_key["7228"]["title"] == "Ξεκινώ Επιχειρηματικά"
    assert by_key["190"]["kind"] == "ggeafs"


def test_normalize_espa_provenance() -> None:
    raw = {"title": "Ενίσχυση επιχειρηματικότητας - ΕΣΠΑ",
           "link": "https://www.espa.gr/el/Pages/ProclamationsFS.aspx/?item=7320",
           "snippet": "Δράση ενίσχυσης", "item": "", "kind": ""}
    doc = normalize(raw)
    assert doc is not None
    assert doc["source"] == "funder_espa"
    assert doc["source_id"] == "proclamationsfs-7320"
    assert doc["source_url"].endswith("ProclamationsFS.aspx?item=7320")
    assert doc["call_status"] == "forecast"
    assert doc["raw"]["via"] == "searxng"
    assert "site:espa.gr" in doc["summary"]

    hr = normalize({"title": "Πρόσκληση για απόσπαση υπαλλήλου",
                    "link": "https://www.espa.gr/el/Pages/GGEAFS.aspx?item=1",
                    "item": "1", "kind": "ggeafs"})
    assert hr is None
