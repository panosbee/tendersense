"""Tests: registry key matching (base-name, deterministic)."""
from __future__ import annotations

from backend.core.investsense.risk_keys import base_name, best_key

CANDS = [
    ("πλαισιο computers aebe", "ΠΛΑΙΣΙΟ COMPUTERS AEBE"),
    ("πλαισιο computers", "ΠΛΑΙΣΙΟ COMPUTERS Α.Ε.Β.Ε."),
    ("πλαισιο computers ανωνυμη εμπορικη", "ΠΛΑΙΣΙΟ COMPUTERS ΑΝΩΝΥΜΗ"),
    ("αλλος κλειδι", "ΑΛΛΗ ΕΤΑΙΡΕΙΑ ΑΕ"),
]


def test_base_name_strips_corporate_suffixes():
    assert base_name("ΠΛΑΙΣΙΟ COMPUTERS Α.Ε.Β.Ε.") == "πλαισιο computers"
    assert base_name("ΠΛΑΙΣΙΟ COMPUTERS ΑΕΒΕ") == "πλαισιο computers"
    assert base_name("AUTOHELLAS AEBE") == "autohellas"
    assert base_name("") == ""


def test_best_key_exact_base():
    assert best_key("ΠΛΑΙΣΙΟ COMPUTERS ΑΕΒΕ", CANDS) \
        == "πλαισιο computers aebe"


def test_best_key_no_false_positive():
    assert best_key("JUMBO ΑΝΩΝΥΜΗ", CANDS) is None
    assert best_key("ΑΛΛΗ", CANDS) is None  # < min length


def test_best_key_containment():
    cands = [("x key", "ΠΛΑΙΣΙΟ COMPUTERS ΑΝΩΝΥΜΗ ΕΜΠΟΡΙΚΗ ΚΑΙ")]
    assert best_key("ΠΛΑΙΣΙΟ COMPUTERS ΑΕΒΕ", cands) == "x key"


def test_ane_vs_ane_latin():
    # ΜΙΝΩΙΚΑΙ ΓΡΑΜΜΑΙ ΑΝΕ (γράφος) vs μινωικαι γραμμαι ane (registry)
    cands = [("μινωικαι γραμμαι ane", "ΜΙΝΩΙΚΑΙ ΓΡΑΜΜΑΙ ANE")]
    assert base_name("ΜΙΝΩΙΚΑΙ ΓΡΑΜΜΑΙ ΑΝΕ") == "μινωικαι γραμμαι"
    assert best_key("ΜΙΝΩΙΚΑΙ ΓΡΑΜΜΑΙ ΑΝΕ", cands) \
        == "μινωικαι γραμμαι ane"


def test_prefix_two_tokens_fallback():
    cands = [("k", "ΜΙΝΩΙΚΑΙ ΓΡΑΜΜΑΙ ΝΑΥΤΙΛΙΑΚΗ")]
    assert best_key("ΜΙΝΩΙΚΑΙ ΓΡΑΜΜΑΙ ΑΝΕ", cands) == "k"
