"""Tests — LLM text guards (degenerate «취취취» glitch σε narrations)."""
from __future__ import annotations

from backend.core.investsense.scenarios import _degenerate


def test_degenerate_detects_runaway_repeat():
    assert _degenerate("η 취취취취취취취취취취취취취취취취취취취취취취취취취취취") is True
    assert _degenerate("α" * 16) is True


def test_degenerate_allows_normal_text():
    assert _degenerate("Κανονικό κείμενο ανάλυσης — καμία επανάληψη.") is False
    assert _degenerate("P: 8% → 19% (+11pp) — καλή εικόνα.") is False
    # οριακό: 14 επαναλήψεις = ΟΚ (π.χ. διαχωριστικά)
    assert _degenerate("α" * 14) is False
    assert _degenerate("") is False
    assert _degenerate(None) is False
