"""Tests: Οργανωσιακή μνήμη (pure — normalize + format)."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.core.investsense.memory import (MAX_TEXT, format_memories_block,
                                             normalize_memory_text)


def test_normalize_cleans_and_caps() -> None:
    out = normalize_memory_text("   πολλα   κενα\n\nεδω  ", kind="fact")
    assert out == {"text": "πολλα κενα εδω", "kind": "fact"}
    huge = normalize_memory_text("x" * 1000)
    assert len(huge["text"]) == MAX_TEXT


def test_normalize_rejects_empty_and_bad_kind() -> None:
    assert normalize_memory_text("") is None
    assert normalize_memory_text("a") is None
    out = normalize_memory_text("κατι σημαντικο", kind="weird")
    assert out["kind"] == "note"


def test_format_block_empty_teaches() -> None:
    block = format_memories_block([])
    assert "remember" in block and "recall" in block


def test_format_block_with_items() -> None:
    items = [{"text": "Ο πελατης Α θελει data centers", "kind": "fact",
              "company_name": "ΑΛΦΑ ΑΕ",
              "created_at": datetime(2026, 10, 6, tzinfo=timezone.utc)},
             {"text": "Αποφασισαμε να μην προχωρησουμε", "kind": "decision"}]
    block = format_memories_block(items)
    assert "πληροφορία" in block
    assert "ΑΛΦΑ ΑΕ" in block
    assert "απόφαση" in block
    assert "06/10/2026" in block
