"""Tests: Lineage (pure — summarize!)."""
from __future__ import annotations

from backend.core.investsense.lineage import summarize_chain


def test_summarize_complete() -> None:
    chain = [
        {"step": "DECISION"},
        {"step": "MODEL"},
        {"step": "SOURCE", "items": [{"ref": "ΑΔΑ1", "url": "http://x"},
                                     {"ref": "ΑΔΑ2", "url": None}]},
    ]
    s = summarize_chain(chain)
    assert s["steps"] == 3
    assert s["source_records"] == 2
    assert s["complete"] is True
    assert s["has_documents"] is True


def test_summarize_no_sources() -> None:
    s = summarize_chain([{"step": "DECISION"}])
    assert s["complete"] is False
    assert s["source_records"] == 0


def test_summarize_empty() -> None:
    s = summarize_chain([])
    assert s["complete"] is False
    assert s["steps"] == 0
