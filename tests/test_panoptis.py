"""Tests — ΠΑΝΟΠΤΗΣ extraction (DOCX/XLSX χωρίς dependencies)."""
import io
import zipfile

from backend.core.knowledge.panoptis import _extract_docx, _extract_xlsx, _chunk


def _make_docx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml",
                   '<?xml version="1.0"?><w:document xmlns:w="x">'
                   + "".join(f"<w:p><w:t>{t}</w:t></w:p>" for t in text.split("."))
                   + "</w:document>")
    return buf.getvalue()


def _make_xlsx(values: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml",
                   '<?xml version="1.0"?><sst xmlns="x">'
                   + "".join(f"<si><t>{v}</t></si>" for v in values)
                   + "</sst>")
    return buf.getvalue()


def test_docx_extraction():
    text = _extract_docx(_make_docx("Πρόσκληση ΕΣΠΑ. Προϋπολογισμός 500000. ΑΔΑ 1234"))
    assert "Πρόσκληση" in text
    assert "500000" in text


def test_xlsx_extraction():
    text = _extract_xlsx(_make_xlsx(["έργο", "κωδικός", "ποσό"]))
    assert "έργο" in text
    assert "ποσό" in text


def test_chunking():
    chunks = _chunk("α" * 1500)
    assert len(chunks) == 3
    assert all(len(c) <= 600 for c in chunks)
