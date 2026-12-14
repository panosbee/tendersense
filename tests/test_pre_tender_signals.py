"""Tests — ταξινόμηση pre-tender σημάτων Διαύγειας."""
from backend.core.crawler.pre_tender_signals import classify_decision_type


def test_types():
    assert classify_decision_type("Έγκριση σκοπιμότητας του έργου Χ") == "έγκριση σκοπιμότητας"
    assert classify_decision_type("Προγραμματική σύμβαση μεταξύ Δήμου και ΑΕ") == "προγραμματική σύμβαση"
    assert classify_decision_type("Ανάληψη υποχρέωσης δαπάνης") == "ανάληψη υποχρέωσης"
    assert classify_decision_type("1η τροποποίηση προϋπολογισμού") == "τροποποίηση προϋπολογισμού"
    assert classify_decision_type("Πρόσκληση σε δημόσια διαβούλευση") == "διαβούλευση"
    assert classify_decision_type("Έγκριση πρακτικού") == "άλλο"


def test_types_no_accents():
    assert classify_decision_type("αναληψη υποχρεωσης") == "ανάληψη υποχρέωσης"
    assert classify_decision_type("ΑΝΑΜΟΡΦΩΣΗ ΠΡΟΫΠΟΛΟΓΙΣΜΟΥ") == "τροποποίηση προϋπολογισμού"
