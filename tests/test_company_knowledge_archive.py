from __future__ import annotations

from backend.core.company_knowledge.archive import _extract_xml, classify_document


def test_classify_certificate_from_filename():
    assert classify_document("ISO_27001_2026.pdf", "") == "certificate"
    assert classify_document("asfalistirio.pdf", "Ασφαλιστήριο αστικής ευθύνης") == "insurance"


def test_extract_xml_keeps_tags_and_text():
    text = _extract_xml(b"<root><certificate>ISO 27001</certificate><issuer>TUV</issuer></root>")
    assert "certificate: ISO 27001" in text
    assert "issuer: TUV" in text
