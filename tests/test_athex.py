"""Tests: ATHEX adapter — parser rows, title split, normalize."""
from __future__ import annotations

from backend.core.investsense.sources.athex import (
    AthexAdapter,
    parse_athex_rows,
)

_HTML = """
<table><tbody>
<tr class="odd">
<td><a href="/el/more-options/announcements/anakoinosi-gia-agora-idion-metohon-64">Logismos ΣΥΣΤΗΜΑΤΑ ΠΛΗΡΟΦΟΡΙΚΗΣ Α.Ε. ΑΝΑΚΟΙΝΩΣΗ ΓΙΑ ΑΓΟΡΑ ΙΔΙΩΝ ΜΕΤΟΧΩΝ</a></td>
<td class="mobile-hidden views-field views-field-created" headers="views-field-created">18/09/2026</td>
</tr>
<tr>
<td><a href="/el/more-options/announcements/anakoinosi-ekthesi-diathesis-antlithenton-kefalaion">FOUNTLINK Α.Ε.Β.Ε. ΑΝΑΚΟΙΝΩΣΗ ΓΙΑ ΤΗΝ ΑΓΟΡΑ ΙΔΙΩΝ ΜΕΤΟΧΩΝ</a></td>
<td class="views-field-created">17/09/2026</td>
</tr>
<tr>
<td>Χωρίς link</td><td>—</td>
</tr>
</tbody></table>
"""


def test_parse_rows_extracts_items():
    items = parse_athex_rows(_HTML)
    assert len(items) == 2
    assert "Logismos" in items[0]["title"]
    assert items[0]["title"].endswith("ΜΕΤΟΧΩΝ")
    assert "18/09/2026" not in items[0]["title"]  # κόπηκε στην ημερομηνία
    assert items[0]["date"] == "18/09/2026"
    assert items[0]["path"].startswith("/el/more-options/announcements/")


def test_normalize_signal():
    adapter = AthexAdapter()
    sig = adapter.normalize({
        "title": "Logismos ΣΥΣΤΗΜΑΤΑ ΠΛΗΡΟΦΟΡΙΚΗΣ Α.Ε. ΑΝΑΚΟΙΝΩΣΗ ΓΙΑ ΑΓΟΡΑ ΙΔΙΩΝ ΜΕΤΟΧΩΝ",
        "path": "/el/more-options/announcements/anakoinosi-gia-agora-idion-metohon-64",
        "date": "18/09/2026",
    })
    assert sig is not None
    assert sig["signal_type"] == "corporate_action"
    assert sig["stage"] == "announced"
    assert sig["authority"].startswith("Euronext")
    assert sig["source_id"].startswith("athex-")
    assert sig["source_url"].startswith("https://athens.euronext.com/")


def test_normalize_rejects_short():
    adapter = AthexAdapter()
    assert adapter.normalize({"title": "Μικρό", "path": "/x"}) is None
    assert adapter.normalize({"title": "Αρκετά μεγάλος τίτλος", "path": ""}) is None


def test_athex_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert "athex" in ADAPTERS
    assert len(ADAPTERS) == 10
