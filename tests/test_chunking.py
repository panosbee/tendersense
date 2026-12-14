"""Regression tests: πολυπροϊοντικά έγγραφα ΔΕΝ συνδέονται σε ένα SKU.

Αναπαράγει το bug report #1/#2: 5 προϊόντα σε ένα PDF — τα facts του κάθε
προϊόντος πρέπει να μένουν στο δικό του chunk, ποτέ να μη μολύνονται.
"""
from backend.core.product_knowledge.chunking import (
    attribute_facts_to_chunks,
    split_document_by_skus,
)

TEXT = """[PAGE 1]
MEDIFLOW HELLAS — ΤΕΧΝΙΚΕΣ ΠΡΟΔΙΑΓΡΑΦΕΣ
Χειρουργικά γάντια latex, αποστειρωμένα, χωρίς πούδρα, Νο 7,5
MF-GLV-7501
Υλικό: Latex
Πρότυπο: EN 455-2

[PAGE 2]
Ουροκαθετήρας Foley 100% σιλικόνης, δίοδος, CH 16
MF-CTH-1602
Υλικό: Σιλικόνη
Πρότυπο: EN 1616

[PAGE 3]
Σύριγγα μιας χρήσης 3 ml με βελόνα 21G
MF-SYR-0321
Πρότυπο: EN ISO 7886-1

[PAGE 4]
Φίλτρο λευκαφαίρεσης ολικού αίματος, 450 ml
MF-FLT-5004
Πρότυπο: EN ISO 1135-4

[PAGE 5]
Αυτοκόλλητο διαφανές επίθεμα πολυουρεθάνης
MF-DRS-0709
Πρότυπο: EN 13726-2
"""

SKUS = ["MF-GLV-7501", "MF-CTH-1602", "MF-SYR-0321", "MF-FLT-5004", "MF-DRS-0709"]


def test_split_finds_all_skus():
    chunks, found, unknown = split_document_by_skus(TEXT, SKUS)
    assert len(chunks) == 5
    assert found == set(SKUS)
    assert unknown is False


def test_facts_stay_in_their_chunk():
    chunks, _found, _unknown = split_document_by_skus(TEXT, SKUS)
    facts = [
        {"key": "Πρότυπο", "value": "EN 455-2", "evidence": [{"quote": "Πρότυπο: EN 455-2"}]},
        {"key": "Πρότυπο", "value": "EN ISO 1135-4", "evidence": [{"quote": "Πρότυπο: EN ISO 1135-4"}]},
        {"key": "Πρότυπο", "value": "EN 13726-2", "evidence": [{"quote": "Πρότυπο: EN 13726-2"}]},
    ]
    attribute_facts_to_chunks(facts, [], chunks)
    by_sku = {c.sku: [f["value"] for f in c.facts] for c in chunks}
    assert by_sku["MF-GLV-7501"] == ["EN 455-2"]
    assert by_sku["MF-FLT-5004"] == ["EN ISO 1135-4"]
    assert by_sku["MF-DRS-0709"] == ["EN 13726-2"]
    # Κανένα άλλο SKU δεν «είδε» ξένο fact
    expected_owner = {
        "EN 455-2": "MF-GLV-7501",
        "EN ISO 1135-4": "MF-FLT-5004",
        "EN 13726-2": "MF-DRS-0709",
    }
    for sku, values in by_sku.items():
        for v in values:
            assert expected_owner.get(v) == sku, f"{v} βρέθηκε σε λάθος chunk {sku}"


def test_unknown_skus_block_autolink():
    text = "Άγνωστο προϊόν\nZZZ-UNKNOWN-999\nΠρότυπο: XYZ"
    chunks, found, unknown = split_document_by_skus(text, SKUS)
    assert found == set()
    assert unknown is True
    assert len(chunks) == 1 and chunks[0].sku is None


def test_no_skus_single_chunk():
    text = "Ένα απλό έγγραφο χωρίς κωδικούς προϊόντων."
    chunks, found, unknown = split_document_by_skus(text, SKUS)
    assert len(chunks) == 1
    assert chunks[0].sku is None
    assert unknown is False
