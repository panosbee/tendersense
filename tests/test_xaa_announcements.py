"""Tests: 🏛 Ανακοινώσεις ΧΑ — pure parser + classification."""
from __future__ import annotations

from backend.core.investsense.xaa_announcements import classify, parse_rows

SAMPLE = """<table class="cols-3 view-table" data-role="table">
<thead><tr><th class="views-field-field-issuer">Εταιρεία</th>
<th class="views-field-title">Τίτλος</th>
<th class="views-field-created">Ημερομηνία</th></tr></thead>
<tbody>
<tr>
<td class="views-field views-field-field-issuer">JUMBO ΑΝΩΝΥΜΗ ΕΜΠΟΡΙΚΗ ΕΤΑΙΡΙΑ</td>
<td class="views-field views-field-title"><a href="/el/more-options/announcements/jumbo-gnostopoiisi">ΓΝΩΣΤΟΠΟΙΗΣΗ ΜΕΤΑΒΟΛΗΣ ΠΟΣΟΣΤΟΥ ΔΙΚΑΙΩΜΑΤΩΝ ΨΗΦΟΥ &gt;=5%</a></td>
<td class="views-field views-field-created"><time datetime="2026-10-16T17:36:00+03:00">16-10-2026 17:36</time></td>
</tr>
<tr>
<td class="views-field views-field-field-issuer">AUTOHELLAS AΝΩΝΥΜΟΣ</td>
<td class="views-field views-field-title"><a href="/el/more-options/announcements/autohellas">ΑΝΑΚΟΙΝΩΣΗ ΓΙΑ ΑΠΟΚΤΗΣΗ ΙΔΙΩΝ ΜΕΤΟΧΩΝ</a></td>
<td class="views-field views-field-created"><time>16-10-2026 17:23</time></td>
</tr>
</tbody></table>"""


def test_parse_rows():
    rows = parse_rows(SAMPLE)
    assert len(rows) == 2
    assert rows[0]["issuer"].startswith("JUMBO")
    assert rows[0]["url"].startswith("https://athens.euronext.com/el/")
    assert rows[0]["published_at"].year == 2026
    assert rows[1]["published_at"] is not None  # text fallback (dd-mm-yyyy)


def test_classify():
    assert classify(
        "ΓΝΩΣΤΟΠΟΙΗΣΗ ΜΕΤΑΒΟΛΗΣ ΠΟΣΟΣΤΟΥ ΔΙΚΑΙΩΜΑΤΩΝ ΨΗΦΟΥ >=5%") \
        == "voting_rights"
    assert classify("ΑΝΑΚΟΙΝΩΣΗ ΓΙΑ ΑΠΟΚΤΗΣΗ ΙΔΙΩΝ ΜΕΤΟΧΩΝ") == "treasury"
    assert classify("ΑΝΑΚΟΙΝΩΣΗ ΑΓΟΡΑΣ ΙΔΙΩΝ ΜΕΤΟΧΩΝ") == "treasury"
    assert classify("ΓΝΩΣΤΟΠΟΙΗΣΗ ΑΠΟΚΤΗΣΗΣ ΜΕΤΟΧΩΝ") == "stake"
    assert classify("ΓΕΚ ΤΕΡΝΑ – Investment Grade από S&P") \
        == "announcement"
    assert classify("ΑΠΟΦΑΣΗ ΓΕΝΙΚΗΣ ΣΥΝΕΛΕΥΣΗΣ") == "agm"
    assert classify("ΔΙΑΝΟΜΗ ΜΕΡΙΣΜΑΤΟΣ") == "dividend"


def test_parse_empty_garbage():
    assert parse_rows("") == []
    assert parse_rows("<html>χωρίς πίνακα</html>") == []
