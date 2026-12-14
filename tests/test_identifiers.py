"""Γ0 — δοκιμές εξαγωγέα θεσμικών αναγνωριστών."""

from backend.core.crawler.identifiers import extract_identifiers


def _by_type(items, t):
    return [i["value"] for i in items if i["type"] == t]


def test_ops_variants():
    text = (
        "Ένταξη της πράξης με κωδικό ΟΠΣ 6001234 στο Πρόγραμμα Ψηφιακός Μετασχηματισμός. "
        "Η πράξη MIS 5123456 χρηματοδοτείται από το ΤΑΑ. "
        "Κωδ. ΟΠΣ: 6012847. "
        "κωδικός έργου ΟΠΣ 999888"
    )
    got = _by_type(extract_identifiers(text), "ops")
    assert "6001234" in got
    assert "5123456" in got
    assert "6012847" in got
    assert "999888" in got


def test_ops_not_false_positive():
    # το «MIS» μέσα σε λέξη δεν πρέπει να πιάσει τίποτα
    text = "Η ΕΠΙΤΡΟΠΗ ΠΑΡΑΚΟΛΟΥΘΗΣΗΣ"
    got = _by_type(extract_identifiers(text), "ops")
    assert got == []


def test_sae_code():
    text = "Το έργο έχει ενάριθμο 2024ΣΕ01610008 του ΠΔΕ."
    got = _by_type(extract_identifiers(text), "sae")
    assert "2024ΣΕ01610008" in got


def test_ada_refs():
    text = (
        "Έχοντας υπόψη την υπ' αριθμ. ΑΔΑ: ΨΞ4Ρ46ΜΤΛΡ-Α7Χ απόφαση ένταξης "
        "και την ΑΔΑ ΩΨ4Κ46ΜΤΛΡ-Ξ7Ψ ανάληψη υποχρέωσης."
    )
    got = _by_type(extract_identifiers(text), "ada")
    assert "ΨΞ4Ρ46ΜΤΛΡ-Α7Χ" in got
    assert "ΩΨ4Κ46ΜΤΛΡ-Ξ7Ψ" in got


def test_adam_refs():
    text = "ΑΔΑΜ: 22REQ0123456789-1 — η σύμβαση αναφέρει το ΑΔΑΜ 23PROC0009876543-2."
    got = _by_type(extract_identifiers(text), "adam")
    assert "22REQ0123456789-1" in got
    assert "23PROC0009876543-2" in got


def test_proclamation_number():
    text = (
        "Διακήρυξη 12/2026 του ΓΝ Χανίων. "
        "υπ' αριθμ. 13/2026 Διακήρυξη του Υπουργείου. "
        "Η Διακήρυξη υπ' αριθμ. 71/2025 ορίζει…"
    )
    got = _by_type(extract_identifiers(text), "proclamation")
    assert "12/2026" in got
    assert "13/2026" in got
    assert "71/2025" in got


def test_dedup():
    text = "κωδικός ΟΠΣ 6001234 … επαναλαμβάνεται ο κωδικός ΟΠΣ 6001234 εδώ."
    got = _by_type(extract_identifiers(text), "ops")
    assert got == ["6001234"]


def test_mixed_document():
    text = (
        "ΑΠΟΦΑΣΗ ΕΝΤΑΞΗΣ\n"
        "Εντάσσεται η πράξη «Ψηφιακός Μετασχηματισμός» με κωδικό ΟΠΣ 6001234 "
        "και ενάριθμο 2023ΣΕ01610012, στο ΕΣΠΑ 2021-2027. "
        "Έχοντας υπόψη την ΑΔΑ: ΨΞ4Ρ46ΜΤΛΡ-Α7Χ.\n"
        "Η διακήρυξη 12/2026 δημοσιεύθηκε με ΑΔΑΜ 22REQ0123456789-1."
    )
    items = extract_identifiers(text)
    assert _by_type(items, "ops") == ["6001234"]
    assert "2023ΣΕ01610012" in _by_type(items, "sae")
    assert "ΨΞ4Ρ46ΜΤΛΡ-Α7Χ" in _by_type(items, "ada")
    assert "22REQ0123456789-1" in _by_type(items, "adam")
    assert "12/2026" in _by_type(items, "proclamation")
    # κάθε item έχει context
    assert all(i["context"] for i in items)


def test_empty_text():
    assert extract_identifiers("") == []
    assert extract_identifiers(None) == []


def test_ops_typographic_variants():
    # 10 μορφές γραφής με τυπογραφικά — το regex πρέπει να αντέχει
    variants = [
        "κωδικός ΟΠΣ 6001234",
        "κωδ. ΟΠΣ 6001234",
        "ΚΩΔΙΚΟΣ ΟΠΣ: 6001234",
        "κωδικος οπσ 6001234",
        "κωδ. ΟΠΣ: 6001234",
        "MIS 6001234",
        "MIS: 6001234",
        "MIS-6001234",
        "(MIS: 6001234)",
        "κωδικός έργου ΟΠΣ 6001234",
    ]
    for v in variants:
        got = _by_type(extract_identifiers(v), "ops")
        assert "6001234" in got, f"variant failed: {v}"


def test_sae_typographic_variants():
    variants = [
        "ενάριθμο 2023ΣΕ01610012",
        "ενάριθμος Ε2024ΣΕ01610008",
        "κωδικός ΣΑΕ 2025ΝΑ48900013",
        "(2022ΤΑ01900016)",
    ]
    for v in variants:
        got = _by_type(extract_identifiers(v), "sae")
        assert got, f"variant failed: {v}"


def test_ops_rejects_date_noise():
    # ημερομηνίες και τηλέφωνα δεν είναι ΟΠΣ
    text = "Στις 08/08/2026 υπογράφηκε. Τηλ. 2813404529."
    assert _by_type(extract_identifiers(text), "ops") == []
