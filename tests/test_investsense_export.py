"""Tests: InvestSense export — Word briefs."""
from __future__ import annotations


def test_brief_to_docx_returns_docx() -> None:
    from backend.core.investsense.export import brief_to_docx

    data = brief_to_docx("Τίτλος Brief",
                         "## Ενότητα\n\n- σημείο ένα\n\n**Έμφαση** κείμενο\n\n1. πρώτο")
    assert data[:2] == b"PK"  # docx = zip container
    assert len(data) > 2000


def test_brief_to_docx_empty_markdown_ok() -> None:
    from backend.core.investsense.export import brief_to_docx

    data = brief_to_docx("Τίτλος", " ")
    assert data[:2] == b"PK"
