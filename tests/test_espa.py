"""Tests: ΕΣΠΑ adapter — parser, φίλτρο έτους, contractor stage."""
from __future__ import annotations

from backend.core.investsense.sources.espa import (
    EspaAdapter,
    _to_year,
    parse_espa_rows,
)

_HEADERS = (
    "PROGRAMME", "PRIORITY", "SPECIFIC OBJECTIVE_CODES", "OPERATION ID",
    "OPERATION NAME", "ID_TDP", "EPIXEIRIMATIKOTITA",
    "OPERATION OF STRATEGIC IMPORTANCE",
    "PURPOSE AND EXPECTED OR ACTUAL ACHIEVEMENTS", "OPERATION START DATE",
    "EXPECTED OR ACTUAL DATE OF COMPLETION OF OPERATION", "COUNTRY",
    "TYPE_OF_INTEVENTION", "TOTAL_COST_OPERATION",
    "ELIGIBLE PUBLIC EXPENDITURE", "EU_CONTRIBUTION", "UNION_COFIN_RATE",
    "FUND", "BENEFICIARY ID", "LOCATION OF BENEFICIARY", "BENEFICIARY TYPE",
    "CONTRACTOR_NAME", "FISHING_FLEET", "BENEF_NAME",
)


def _row(op_id, name, start, cost, ben, ben_id, contractor,
         fund="ΕΤΠΑ", eu=1000.0, end=46444.0):
    r: list = [""] * 24
    r[0], r[1], r[2] = "2021EL16FFPR002", "1- Ψηφιακός", "RSO1.2"
    r[3], r[4], r[9], r[10] = op_id, name, start, end
    r[13], r[15], r[17] = cost, eu, fund
    r[18], r[21], r[23] = ben_id, contractor, ben
    return tuple(r)


# 46100 ≈ 2026-03, 45000 ≈ 2023-03 (Excel serials)
_ROWS = [
    _HEADERS,
    _row(6001141.0, "Ανάπτυξη Εφαρμογών Έξυπνων Πόλεων", 46100.0, 885901.2,
         "ΔΗΜΟΣ ΕΛΑΣΣΟΝΑΣ", "40131194", "MINDS ON ΕΤΕΡΟΡΡΥΘΜΗ|"),
    _row(6000341.0, "Παλιό έργο 2023", 45000.0, 50000.0,
         "ΔΗΜΟΣ Χ", "12345678", ""),
    _row(7000111.0, "Νέο έργο 2026", 46150.0, 100000.0,
         "ΔΗΜΟΣ Ψ", "99999999", ""),
]


def test_year_filter():
    items = parse_espa_rows(_ROWS, min_year=2026)
    assert len(items) == 2
    names = [i["name"] for i in items]
    assert "Παλιό έργο 2023" not in names
    assert items[0]["start_year"] == 2026


def test_contractor_split():
    items = parse_espa_rows(_ROWS, min_year=2026)
    first = items[0]
    assert first["contractors"] == ["MINDS ON ΕΤΕΡΟΡΡΥΘΜΗ"]
    assert first["beneficiary"] == "ΔΗΜΟΣ ΕΛΑΣΣΟΝΑΣ"
    assert first["beneficiary_vat"] == "40131194"
    assert first["total_cost"] == 885901.2


def test_normalize_stage_by_contractor():
    adapter = EspaAdapter()
    items = parse_espa_rows(_ROWS, min_year=2026)
    awarded = adapter.normalize(items[0])
    planning = adapter.normalize(items[1])
    assert awarded["stage"] == "awarded"
    assert awarded["source_id"] == "espa-6001141"
    assert awarded["signal_type"] == "funding_program"
    assert awarded["contractors"] == ["MINDS ON ΕΤΕΡΟΡΡΥΘΜΗ"]
    assert planning["stage"] == "planning"
    assert planning["source_id"] == "espa-7000111"


def test_normalize_rejects_short():
    adapter = EspaAdapter()
    assert adapter.normalize({"name": "Μικ", "operation_id": "1"}) is None
    assert adapter.normalize({"name": "Αρκετά μεγάλο έργο", "operation_id": ""}) is None


def test_to_year_serial_and_string():
    assert _to_year(46100.0) == 2026
    assert _to_year("15/11/2025") == 2025
    assert _to_year(None) is None
    assert _to_year(123.0) is None


def test_espa_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert "espa" in ADAPTERS
    assert len(ADAPTERS) == 10
