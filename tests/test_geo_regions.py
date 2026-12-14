"""Tests — ντετερμινιστικό γεωγραφικό mapping (περιφέρειες)."""
from backend.core.geo.regions import (
    region_from_nuts,
    region_from_organization,
    tender_passes_region,
)


def test_nuts_mapping():
    assert region_from_nuts("EL51") == "Ανατολική Μακεδονία & Θράκη"
    assert region_from_nuts("EL532") == "Δυτική Μακεδονία"
    assert region_from_nuts("EL30") == "Αττική"
    assert region_from_nuts(None) is None
    assert region_from_nuts("XX") is None


def test_organization_mapping():
    assert region_from_organization("ΝΟΜ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ ΚΟΖΑΝΗΣ") == "Δυτική Μακεδονία"
    assert region_from_organization("ΔΗΜΟΣ ΞΑΝΘΗΣ") == "Ανατολική Μακεδονία & Θράκη"
    assert region_from_organization("ΠΕΡΙΦΕΡΕΙΑ ΑΤΤΙΚΗΣ") == "Αττική"
    assert region_from_organization("ΝΟΜ.ΓΕΝ. ΝΟΣΟΚΟΜΕΙΟ ΗΡΑΚΛΕΙΟΥ") == "Κρήτη"
    assert region_from_organization("5Η ΥΓΕΙΟΝΟΜΙΚΗ ΠΕΡΙΦΕΡΕΙΑ ΘΕΣΣΑΛΙΑΣ") == "Θεσσαλία"
    # ΑΡΓΟΣΤΟΛΙ ≠ ΑΡΓΟΣ (word boundary)
    assert region_from_organization("ΔΗΜΟΣ ΑΡΓΟΣΤΟΛΙΟΥ") == "Ιόνια Νησιά"
    assert region_from_organization("ΑΝΕΞΑΡΤΗΤΟΣ ΔΙΑΧΕΙΡΙΣΤΗΣ ΕΝΕΡΓΕΙΑΣ") is None


def test_pass_filter():
    # Χωρίς δηλωμένες περιφέρειες: όλα περνάνε
    assert tender_passes_region("ΔΗΜΟΣ ΞΑΝΘΗΣ", []) is True
    # Άγνωστη περιφέρεια: fail-open
    assert tender_passes_region("ΚΑΠΟΙΟΣ ΟΡΓΑΝΙΣΜΟΣ", ["Κρήτη"]) is True
    # Σίγουρα εκτός: κόβεται
    assert tender_passes_region("ΔΗΜΟΣ ΞΑΝΘΗΣ", ["Κρήτη"]) is False
    assert tender_passes_region("ΔΗΜΟΣ ΞΑΝΘΗΣ", ["Ανατολική Μακεδονία & Θράκη"]) is True
