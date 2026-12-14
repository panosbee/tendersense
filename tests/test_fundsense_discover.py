"""Tests για FundSense F4a Discover v0 (pure)."""
from __future__ import annotations

from datetime import date, datetime, timezone

from backend.core.fundsense.discover import (
    build_opportunities,
    extract_deadline,
    is_funding_opportunity,
)

ISSUE = datetime(2026, 7, 1, tzinfo=timezone.utc)


def test_is_funding_opportunity() -> None:
    assert is_funding_opportunity(
        "ΠΡΟΣΚΛΗΣΗ ΜΕ ΤΙΤΛΟ «Δράση 4.11.14 - Υπηρεσίες»",
        "πρόσκληση χρηματοδότησης")
    assert is_funding_opportunity(
        "Πρόσκληση υποβολής αιτήσεων χρηματοδότησης για την Δράση 1.1.2.1",
        "πρόσκληση χρηματοδότησης")
    assert not is_funding_opportunity(
        "ΠΡΟΣΚΛΗΣΗ ΥΠΟΒΟΛΗΣ ΠΡΟΣΦΟΡΑΣ για την ανάθεση",
        "πρόσκληση χρηματοδότησης")
    assert not is_funding_opportunity(
        "ΔΗΜΙΟΥΡΓΙΑ ΠΡΟΣΚΛΗΣΗΣ ΥΠΟΒΟΛΗΣ ΠΡΟΣΦΟΡΑΣ ΓΙΑ ΤΗΝ ΣΥΝΑΨΗ ΣΥΜΒΑΣΗΣ",
        "πρόσκληση χρηματοδότησης")
    assert not is_funding_opportunity(
        "Πρόσκληση Εκδήλωσης Ενδιαφέροντος Τμήματος Τουρκικών Σπουδών",
        "πρόσκληση χρηματοδότησης")
    assert not is_funding_opportunity(
        "Πρόσκληση σε Διαπραγμάτευση - Υποέργο 3ο",
        "πρόσκληση χρηματοδότησης")
    assert not is_funding_opportunity(
        "ΑΝΑΚΛΗΣΗ ΤΗΣ ΠΡΟΣΚΛΗΣΗΣ ΜΕ ΤΙΤΛΟ «Δράση 2.5.2.2»",
        "πρόσκληση χρηματοδότησης")
    assert not is_funding_opportunity(
        "ΠΡΟΣΚΛΗΣΗ ΜΕ ΤΙΤΛΟ «Δράση 1.1»", "άλλο")


def test_v2_positive_required_for_non_espa_sources() -> None:
    assert not is_funding_opportunity(
        "ΠΡΟΣΚΛΗΣΗ ΓΙΑ ΤΗΝ ΥΠΟΒΟΛΗ ΠΡΟΤΑΣΗΣ ΜΕ ΤΙΤΛΟ «Εκπόνηση μελετών»",
        "πρόσκληση χρηματοδότησης", "texniko")
    assert is_funding_opportunity(
        "Πρόσκληση ειδικού σκοπού χωρίς λέξεις-κλειδιά",
        "πρόσκληση χρηματοδότησης", "espa")


def test_v2_hard_negatives_win_over_positive() -> None:
    assert not is_funding_opportunity(
        "Ολοκλήρωση έργου «Δράσεις 11.1.2 — ΒΙΟΛΟΓΙΚΗ ΓΕΩΡΓΙΑ»",
        "πρόσκληση χρηματοδότησης", "entaxi")
    assert not is_funding_opportunity(
        "ΤΒ ΠΡΟΣΚΛΗΣΗ CATERING ΔΕΘ 2026",
        "πρόσκληση χρηματοδότησης", "texniko")
    assert not is_funding_opportunity(
        "Αποτελέσματα πρόσκλησης με κωδ. HERON.469",
        "πρόσκληση χρηματοδότησης", "analipsi")
    assert not is_funding_opportunity(
        "Συγκρότηση Επιτροπής διενέργειας της Πρόσκλησης 409/2026",
        "πρόσκληση χρηματοδότησης", "skopimotita")
    assert not is_funding_opportunity(
        "Πρόσκληση για την προμήθεια Υγειονομικού υλικού",
        "πρόσκληση χρηματοδότησης", "skopimotita")


def test_v2_legit_grant_calls_survive() -> None:
    assert is_funding_opportunity(
        "ΠΡΟΣΚΛΗΣΗ «ΠΠΑ ΠΕΡΙΦΕΡΕΙΑΣ ΙΟΝΙΩΝ ΝΗΣΩΝ 2026-2030»",
        "πρόσκληση χρηματοδότησης", "texniko")
    assert is_funding_opportunity(
        "Έγκριση υποβολής πρότασης χρηματοδότησης της πρόσκλησης 01",
        "πρόσκληση χρηματοδότησης", "entaxi")


def test_extract_deadline() -> None:
    assert extract_deadline(
        "προθεσμία υποβολής έως 30/09/2026 για την πράξη", ISSUE) == date(2026, 9, 30)
    assert extract_deadline(
        "κυρώθηκε με το Π.Δ. 63/2005 (ΦΕΚ 98/Α/22-04-2005)", ISSUE) is None
    assert extract_deadline(
        "Ηράκλειο, 01/07/2026 Α.Π.: 1234", ISSUE) is None
    assert extract_deadline("προθεσμία 30/09/2029", ISSUE) is None
    assert extract_deadline("χωρίς ημερομηνία", ISSUE) is None
    assert extract_deadline(None, ISSUE) is None


def test_extract_deadline_greek_months() -> None:
    assert extract_deadline(
        "προθεσμία υποβολής έως 30 Σεπτεμβρίου 2026", ISSUE) == date(2026, 9, 30)
    assert extract_deadline(
        "καταληκτική ημερομηνία: 15 Οκτωβρίου", ISSUE) == date(2026, 10, 15)
    assert extract_deadline(
        "μέχρι 10 Ιανουαρίου", ISSUE) == date(2027, 1, 10)
    assert extract_deadline(
        "ΕΩΣ 5 ΔΕΚΕΜΒΡΙΟΥ 2026", ISSUE) == date(2026, 12, 5)
    assert extract_deadline(
        "έως 30 Φεβρουαρίου 2026", ISSUE) is None
    assert extract_deadline(
        "έως 30 Σεπτεμβρίου 2029", ISSUE) is None


def test_extract_region() -> None:
    from backend.core.fundsense.discover import extract_region
    assert extract_region(
        "ΠΠΑ Περιφέρειας Ιονίων Νήσων 2026-2030") == "Ιόνια Νησιά"
    assert extract_region(
        "ΠΡΟΣΚΛΗΣΗ ΓΙΑ ΠΡΟΤΑΣΗ ΣΤΟ «ΤΠΑ Περιφέρειας Βορείου Αιγαίου»") == "Βόρειο Αιγαίο"
    assert extract_region("Δράση για την Κεντρική Μακεδονία") == "Κεντρική Μακεδονία"
    assert extract_region("Δράση 4.6.2.2 - Τουριστική Προβολή") is None
    assert extract_region(None) is None


def test_urgency_and_sorting() -> None:
    docs = [
        _doc("ΠΡΟΣΚΛΗΣΗ ΜΕ ΤΙΤΛΟ «Δράση Α»",
             enriched_text="προθεσμία έως 20/08/2026"),
        _doc("ΠΡΟΣΚΛΗΣΗ ΜΕ ΤΙΤΛΟ «Δράση Β»",
             enriched_text="προθεσμία έως 05/08/2026"),
        _doc("ΠΡΟΣΚΛΗΣΗ ΜΕ ΤΙΤΛΟ «Δράση Γ»"),
    ]
    out = build_opportunities(docs, today=date(2026, 8, 1))
    urgs = [r["urgency"] for r in out["rows"]]
    assert urgs[0] == "expiring" and out["rows"][0]["days_left"] == 4
    assert urgs[1] == "open" and out["rows"][1]["days_left"] == 19
    assert urgs[2] == "unknown"
    assert out["stats"]["expiring"] == 1


def _doc(subject: str, **kw) -> dict:
    base = {
        "subject": subject, "call_type": "πρόσκληση χρηματοδότησης",
        "issue_date": ISSUE, "ada": "ΑΔΑ-1", "source": "espa",
        "organization": "Φορέας", "amount_eur": None, "enriched_text": "",
    }
    base.update(kw)
    return base


def test_build_opportunities_filters_and_stats() -> None:
    docs = [
        _doc("ΠΡΟΣΚΛΗΣΗ ΜΕ ΤΙΤΛΟ «Δράση 1.1»", amount_eur=500000,
             enriched_text="προθεσμία υποβολής έως 30/09/2026"),
        _doc("ΑΝΑΚΛΗΣΗ ΤΗΣ ΠΡΟΣΚΛΗΣΗΣ «Δράση 1.1»"),
        _doc("ΠΡΟΣΚΛΗΣΗ ΥΠΟΒΟΛΗΣ ΠΡΟΣΦΟΡΑΣ για ανάθεση"),
        _doc("Πρόσκληση υποβολής αιτήσεων χρηματοδότησης για την Δράση 1.2.3"),
    ]
    out = build_opportunities(docs, today=date(2026, 8, 1))
    assert out["stats"]["candidates"] == 2
    assert out["stats"]["with_amount"] == 1
    assert out["stats"]["with_deadline"] == 1
    assert out["stats"]["open"] == 1
    assert out["total"] == 2
    first = out["rows"][0]
    assert first["status"] == "open"
    assert first["deadline"] == "2026-09-30"
    assert first["amount_eur"] == 500000
    assert out["rows"][1]["status"] == "unknown"
    assert out["rows"][1]["deadline"] is None


def test_build_opportunities_only_open_and_min_amount() -> None:
    docs = [
        _doc("ΠΡΟΣΚΛΗΣΗ ΜΕ ΤΙΤΛΟ «Δράση 1.1»", amount_eur=500000,
             enriched_text="προθεσμία υποβολής έως 30/09/2026"),
        _doc("Πρόσκληση υποβολής αιτήσεων χρηματοδότησης για την Δράση 1.2.3"),
    ]
    only_open = build_opportunities(docs, only_open=True, today=date(2026, 8, 1))
    assert only_open["total"] == 1
    min_amount = build_opportunities(docs, min_amount=1000000,
                                     today=date(2026, 8, 1))
    assert min_amount["total"] == 0


def test_build_opportunities_amount_from_text() -> None:
    docs = [_doc("ΠΡΟΣΚΛΗΣΗ ΜΕ ΤΙΤΛΟ «Δράση 9.9»",
                 enriched_text="Η δημόσια δαπάνη ανέρχεται σε 2.000.000,00 €")]
    out = build_opportunities(docs, today=date(2026, 8, 1))
    row = out["rows"][0]
    assert row["amount_eur"] == 2000000.0
    assert row["amount_source"] == "text"
