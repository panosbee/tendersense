from __future__ import annotations

import io, zipfile
import pytest

from backend.core.files.validation import UploadRejected, validate_upload


def test_valid_pdf_magic():
    validate_upload("a.pdf", b"%PDF-1.7\n...")


def test_invalid_pdf_rejected():
    with pytest.raises(UploadRejected):
        validate_upload("a.pdf", b"not a pdf")


def test_xml_with_dtd_rejected():
    with pytest.raises(UploadRejected):
        validate_upload("a.xml", b"<!DOCTYPE x [<!ENTITY e SYSTEM 'file:///etc/passwd'>]><x/>")


def test_docx_zip_requires_content_types():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w/>")
    with pytest.raises(UploadRejected):
        validate_upload("a.docx", buf.getvalue())


def test_valid_docx_signature():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w/>")
    validate_upload("a.docx", buf.getvalue())


def test_unsupported_extension():
    with pytest.raises(UploadRejected):
        validate_upload("a.exe", b"MZ")
