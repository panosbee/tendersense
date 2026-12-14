"""Tests: 📉 explained_move — citation validation + fallback (pure!)."""
from __future__ import annotations

from backend.core.market.explained import (
    _fallback_narrative,
    _fmt_eur,
    _parse_explained,
    mentions_any,
)


def test_mentions_any_etairia_variant():
    # «ΕΤΑΙΡΙΑ» (ΧΑ) vs «ΕΤΑΙΡΕΙΑ» (γράφος) — το brand token σώζει!
    assert mentions_any(
        "ΧΑ · JUMBO ΑΝΩΝΥΜΗ ΕΜΠΟΡΙΚΗ ΕΤΑΙΡΙΑ · ΓΝΩΣΤΟΠΟΙΗΣΗ "
        "ΜΕΤΑΒΟΛΗΣ ΠΟΣΟΣΤΟΥ ΔΙΚΑΙΩΜΑΤΩΝ ΨΗΦΟΥ",
        ["JUMBO ΑΝΩΝΥΜΗ ΕΜΠΟΡΙΚΗ ΕΤΑΙΡΕΙΑ"]) is True


def test_mentions_any_two_tokens():
    assert mentions_any(
        "Η SPACE HELLAS ανέλαβε νέο έργο",
        ["SPACE HELLAS ΑΝΩΝΥΜΗ ΕΤΑΙΡΕΙΑ"]) is True
    assert mentions_any(
        "άσχετο κείμενο για άλλες εταιρείες",
        ["JUMBO ΑΝΩΝΥΜΗ ΕΜΠΟΡΙΚΗ ΕΤΑΙΡΕΙΑ"]) is False


def test_mentions_any_generic_safe():
    # Μόνο generic εταιρικές λέξεις στο κείμενο → ΠΟΤΕ false positive
    assert mentions_any(
        "ΑΝΩΝΥΜΗ ΕΜΠΟΡΙΚΗ ΕΤΑΙΡΕΙΑ ανακοίνωση",
        ["JUMBO ΑΝΩΝΥΜΗ ΕΜΠΟΡΙΚΗ ΕΤΑΙΡΕΙΑ"]) is False


def test_parse_valid_with_citations():
    text = ('{"narrative": "Η μετοχή έπεσε [1]. Νέα σύμβαση καταγράφηκε '
            '[2].", "confidence": "medium", "gaps": ["τι έγινε 14/10"]}')
    out = _parse_explained(text, 3)
    assert out is not None
    assert out["confidence"] == "medium"
    assert "[1]" in out["narrative"]
    assert out["gaps"] == ["τι έγινε 14/10"]


def test_parse_rejects_uncited_narrative():
    text = ('{"narrative": "Η μετοχή έπεσε λόγω αγοράς. Δεν υπάρχει άλλη '
            'εξήγηση.", "confidence": "high"}')
    assert _parse_explained(text, 3) is None


def test_parse_rejects_invalid_ids():
    text = '{"narrative": "Κάτι συνέβη [99]."}'
    assert _parse_explained(text, 3) is None


def test_parse_garbage():
    assert _parse_explained("δεν είναι json", 3) is None
    assert _parse_explained("", 3) is None


def test_confidence_clamped():
    text = '{"narrative": "Η κίνηση εξηγείται [1].", "confidence": "ULTRA"}'
    out = _parse_explained(text, 2)
    assert out is not None and out["confidence"] == "low"


def test_fallback_always_cites():
    ev = [
        {"id": 1, "kind": "price", "text": "z=-2.3"},
        {"id": 2, "kind": "news", "text": "είδηση ημέρας"},
    ]
    txt = _fallback_narrative(ev)
    assert "[1]" in txt and "[2]" in txt
    assert "≠" in txt  # συσχέτιση ≠ αιτιότητα


def test_fmt_eur():
    assert _fmt_eur(1234.0) == "€1,234"
    assert _fmt_eur(None) == "€—"
