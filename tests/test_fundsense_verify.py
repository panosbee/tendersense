"""Tests για το deterministic fact-check των FundSense extracts.

Καλύπτουν: quote verification (normalized, OCR-friendly), ποσά, ημερομηνίες
(παραλλαγές format), βάρη, κατασκευασμένα quotes, safety σε None/κενά.
"""
from __future__ import annotations

from backend.core.fundsense.documents import verify_extracts

SOURCE = """\
Η πρόσκληση χρηματοδοτεί έργα κυβερνοασφάλειας με συνολικό προϋπολογισμό
2.900.000 ευρώ ανά θέμα. Οι αιτήσεις υποβάλλονται έως τις 15/03/2026.
Το κριτήριο αξιολόγησης «Αντίκτυπος» έχει βαρύτητα 30% της συνολικής
βαθμολογίας. Δικαίωμα συμμετοχής έχουν ΜΜΕ και φορείς τοπικής αυτοδιοίκησης.\
"""


def _row(**kw):  # noqa: ANN001
    return kw


def test_all_verified_when_supported() -> None:
    extracts = {
        "eligibility": [_row(item="ΜΜΕ", quote="Δικαίωμα συμμετοχής έχουν ΜΜΕ και φορείς τοπικής αυτοδιοίκησης")],
        "budget": [_row(item="συνολικός", amount="2.900.000", quote="συνολικό προϋπολογισμό 2.900.000 ευρώ ανά θέμα")],
        "evaluation": [_row(criterion="Αντίκτυπος", weight="30%", quote="βαρύτητα 30% της συνολικής βαθμολογίας")],
        "deadlines": [_row(item="υποβολή", date="15/03/2026", quote="υποβάλλονται έως τις 15/03/2026")],
    }
    out, stats = verify_extracts(extracts, SOURCE)
    assert stats["checked"] == 4
    assert stats["confirmed"] == 4
    assert stats["flagged"] == 0
    assert all(r["verified"] for rows in out.values() for r in rows)


def test_fabricated_quote_is_flagged() -> None:
    extracts = {
        "eligibility": [_row(item="x", quote="Δικαίωμα συμμετοχής έχουν μόνο μεγάλες επιχειρήσεις άνω των 500 εργαζομένων")],
    }
    out, stats = verify_extracts(extracts, SOURCE)
    assert stats["flagged"] == 1
    assert out["eligibility"][0]["verified"] is False


def test_amount_mismatch_is_flagged() -> None:
    extracts = {
        "budget": [_row(item="x", amount="9.500.000", quote="συνολικό προϋπολογισμό 2.900.000 ευρώ ανά θέμα")],
    }
    out, stats = verify_extracts(extracts, SOURCE)
    assert stats["flagged"] == 1


def test_date_iso_alternative_matches() -> None:
    extracts = {
        "deadlines": [_row(item="x", date="2026-03-15", quote="υποβάλλονται έως τις 15/03/2026")],
    }
    out, stats = verify_extracts(extracts, SOURCE)
    assert stats["confirmed"] == 1


def test_quote_normalization_tolerates_accents_and_punctuation() -> None:
    extracts = {
        "eligibility": [_row(item="x", quote="ΔΙΚΑΙΩΜΑ ΣΥΜΜΕΤΟΧΗΣ ΕΧΟΥΝ ΜΜΕ ΚΑΙ ΦΟΡΕΙΣ ΤΟΠΙΚΗΣ ΑΥΤΟΔΙΟΙΚΗΣΗΣ.")],
    }
    out, stats = verify_extracts(extracts, SOURCE)
    assert stats["confirmed"] == 1


def test_empty_and_none_safety() -> None:
    out, stats = verify_extracts({}, SOURCE)
    assert out == {} and stats == {"checked": 0, "confirmed": 0, "flagged": 0}
    out2, stats2 = verify_extracts(
        {"budget": [_row(item="x", amount=None, quote="")]}, SOURCE)
    assert stats2["flagged"] == 1  # χωρίς quote δεν επαληθεύεται


def test_short_amount_uses_quote_only() -> None:
    """Ποσά <3 ψηφίων («2,9 εκατ.» → «29») ΔΕΝ ψάχνονται στο κείμενο —
    μόνο στο quote, ώστε να μην έχουμε ψευδώς verified."""
    extracts = {
        "budget": [_row(item="x", amount="29", quote="άσχετο απόσπασμα χωρίς νούμερα")],
    }
    out, stats = verify_extracts(extracts, SOURCE)
    # Το «29» δεν υπάρχει στο quote — και δεν επιτρέπεται source fallback
    assert stats["flagged"] == 1
