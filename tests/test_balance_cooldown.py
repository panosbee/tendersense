"""Tests — auto-recovery του AI gate μετά από 402 (balance cooldown)."""
from __future__ import annotations

from backend.core.ai import match_gate as mg


def test_balance_flag_starts_clear() -> None:
    mg.reset_balance_exhausted()
    assert mg.balance_exhausted(now=1000.0) is False


def test_balance_blocks_within_cooldown_then_recovers(monkeypatch) -> None:
    mg.reset_balance_exhausted()
    monkeypatch.setattr(mg, "_balance_cooldown_sec", lambda: 60.0)
    mg._BALANCE_EXHAUSTED_AT = 1000.0
    assert mg.balance_exhausted(now=1010.0) is True   # μέσα στο cooldown
    assert mg.balance_exhausted(now=1061.0) is False  # πέρασε — ξαναπροσπαθεί
    mg.reset_balance_exhausted()


def test_balance_zero_cooldown_never_blocks(monkeypatch) -> None:
    mg.reset_balance_exhausted()
    monkeypatch.setattr(mg, "_balance_cooldown_sec", lambda: 0.0)
    mg._BALANCE_EXHAUSTED_AT = 1000.0
    assert mg.balance_exhausted(now=1000.1) is False
    mg.reset_balance_exhausted()
