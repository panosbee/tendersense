"""PDF text extraction with 3-tier fallback (pdfplumber → pypdf → Tesseract OCR).

Returns plain text plus per-page metadata. Intended for product catalogs,
datasheets and brochures uploaded during onboarding.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

import fitz
import pdfplumber
from loguru import logger
from PIL import Image
from pypdf import PdfReader

from backend.core.documents.ocr import is_available as ocr_available, ocr_image


@dataclass
class PageText:
    page_number: int
    text: str
    char_count: int
    extractor: str  # "pdfplumber" | "pypdf" | "tesseract"


@dataclass
class PdfExtractionResult:
    text: str
    pages: list[PageText] = field(default_factory=list)
    page_count: int = 0
    used_ocr: bool = False
    warnings: list[str] = field(default_factory=list)


_MIN_TEXT_PER_PAGE = 40  # below this we suspect a scanned/image page


def _extract_with_pdfplumber(data: bytes) -> list[PageText]:
    out: list[PageText] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            try:
                text = page.extract_text(x_tolerance=2, y_tolerance=2) or ""
            except Exception as e:  # corrupt page
                logger.warning("pdfplumber page {} failed: {}", i, e)
                text = ""
            out.append(PageText(i, text, len(text), "pdfplumber"))
    return out


def _extract_with_pypdf(data: bytes) -> list[PageText]:
    out: list[PageText] = []
    reader = PdfReader(io.BytesIO(data), strict=False)
    for i, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as e:
            logger.warning("pypdf page {} failed: {}", i, e)
            text = ""
        out.append(PageText(i, text, len(text), "pypdf"))
    return out


def _ocr_pages(data: bytes, page_indices: list[int]) -> dict[int, str]:
    """OCR specific pages via PyMuPDF rendering + Tesseract.

    This avoids a runtime dependency on Poppler/pdftoppm for catalog uploads.
    """
    if not ocr_available():
        return {}

    results: dict[int, str] = {}
    try:
        with fitz.open(stream=data, filetype="pdf") as doc:
            for idx in page_indices:
                if idx < 1 or idx > doc.page_count:
                    continue
                try:
                    page = doc.load_page(idx - 1)
                    zoom = 220 / 72.0
                    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    text = ocr_image(image)
                    results[idx] = text or ""
                except Exception as e:
                    logger.warning("OCR page {} failed: {}", idx, e)
    except Exception as e:
        logger.warning("OCR pipeline failed: {}", e)
    return results


def extract_pdf_text(data: bytes, max_pages: int | None = None) -> PdfExtractionResult:
    """Extract text from a PDF byte string with progressive fallback.

    Strategy:
      1. pdfplumber (best layout fidelity)
      2. pypdf for pages where pdfplumber returned little/nothing
      3. Tesseract OCR for pages still empty (likely scanned)
    """
    warnings: list[str] = []
    try:
        pages = _extract_with_pdfplumber(data)
    except Exception as e:
        logger.warning("pdfplumber failed entirely, falling back to pypdf: {}", e)
        warnings.append(f"pdfplumber failed: {e}")
        try:
            pages = _extract_with_pypdf(data)
        except Exception as e2:
            raise RuntimeError(f"Unable to open PDF: {e2}") from e2

    if max_pages is not None and len(pages) > max_pages:
        warnings.append(f"Truncated to first {max_pages} of {len(pages)} pages")
        pages = pages[:max_pages]

    # Step 2: pypdf for thin pages
    thin_indices = [p.page_number for p in pages if p.char_count < _MIN_TEXT_PER_PAGE]
    if thin_indices:
        try:
            pypdf_pages = {p.page_number: p for p in _extract_with_pypdf(data)}
            for p in pages:
                if p.char_count < _MIN_TEXT_PER_PAGE and p.page_number in pypdf_pages:
                    cand = pypdf_pages[p.page_number]
                    if cand.char_count > p.char_count:
                        p.text, p.char_count, p.extractor = cand.text, cand.char_count, "pypdf"
        except Exception as e:
            logger.warning("pypdf fallback failed: {}", e)

    # Step 3: OCR for still-empty pages
    still_empty = [p.page_number for p in pages if p.char_count < _MIN_TEXT_PER_PAGE]
    used_ocr = False
    if still_empty:
        ocr_text = _ocr_pages(data, still_empty)
        for p in pages:
            if p.page_number in ocr_text and ocr_text[p.page_number].strip():
                p.text = ocr_text[p.page_number]
                p.char_count = len(p.text)
                p.extractor = "tesseract"
                used_ocr = True

    full = "\n\n".join(f"[PAGE {p.page_number}]\n{p.text}".rstrip() for p in pages if p.text.strip())
    return PdfExtractionResult(
        text=full,
        pages=pages,
        page_count=len(pages),
        used_ocr=used_ocr,
        warnings=warnings,
    )


def extract_pdf_file(path: str | Path, max_pages: int | None = None) -> PdfExtractionResult:
    return extract_pdf_text(Path(path).read_bytes(), max_pages=max_pages)
