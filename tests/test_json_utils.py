"""Tests — loads_lenient (tolerant JSON parsing από LLM outputs)."""
from __future__ import annotations

import pytest

from backend.core.ai.json_utils import loads_lenient


def test_control_characters_allowed():
    # Raw newline μέσα σε string — το αυστηρό json.loads το απορρίπτει
    content = '{"a": "γραμμή1\nγραμμή2", "b": 1}'
    assert loads_lenient(content) == {"a": "γραμμή1\nγραμμή2", "b": 1}


def test_code_fences_stripped():
    content = '```json\n{"x": true}\n```'
    assert loads_lenient(content) == {"x": True}


def test_surrounding_text_sliced():
    content = 'Ορίστε το JSON: {"x": 1} Ελπίζω να βοήθησα'
    assert loads_lenient(content) == {"x": 1}


def test_empty_raises():
    with pytest.raises(ValueError):
        loads_lenient("")
    with pytest.raises(ValueError):
        loads_lenient("   ")


def test_invalid_raises():
    with pytest.raises(ValueError):
        loads_lenient("not json at all")
