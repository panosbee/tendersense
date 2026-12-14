"""PDF text extraction with automatic OCR fallback.

Pipeline per PDF:

1. **PyMuPDF (fitz)** is used as the primary text extractor — it is by far
   the fastest backend and handles the searchable PDFs that the Greek public
   sector publishes (≈ 90% of files served by Διαύγεια / iSupplies).
2. For every page that comes back essentially empty (less than
   :data:`OCR_MIN_CHARS_PER_PAGE` characters of text), the page is rendered
   to a 300-DPI image and passed through Tesseract (``ell+eng``).
3. The result is returned as one ``ExtractedPage`` per source page so the
   downstream LLM can reason about structure (tables, footers etc.).

The module is **synchronous** but offloaded to a worker thread by the async
caller (``extract_pdf_text_async``) — PyMuPDF and Tesseract release the GIL
in their hot loops so this scales linearly across CPU cores.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin

import fitz  # PyMuPDF
import httpx
from loguru import logger
from PIL import Image

from backend.core.documents.ocr import is_available as ocr_available, ocr_image

# Pages with fewer than this many extracted characters are considered
# "image-only" and routed to Tesseract.  4 lines × ~10 chars is a sensible
# floor — well below any real procurement page.
OCR_MIN_CHARS_PER_PAGE = 40

# Resolution used when rendering a PDF page for OCR.  300 DPI is the sweet
# spot for Tesseract: lower hurts accuracy, higher just burns CPU.
OCR_RENDER_DPI = 300

# Hard caps to keep the agents responsive even on absurdly large attachments.
MAX_PAGES = 200
MAX_CHARS_TOTAL = 600_000

_WINDOWS_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


@dataclass(slots=True)
class ExtractedPage:
    page_number: int  # 1-based
    text: str
    used_ocr: bool


@dataclass(slots=True)
class ExtractedDocument:
    source_path: Path
    pages: list[ExtractedPage] = field(default_factory=list)
    total_pages: int = 0
    truncated: bool = False

    @property
    def text(self) -> str:
        """Concatenated, page-separated full text."""
        chunks: list[str] = []
        for p in self.pages:
            chunks.append(f"\n\n--- σελίδα {p.page_number} ---\n{p.text.strip()}")
        return "".join(chunks).strip()

    @property
    def char_count(self) -> int:
        return sum(len(p.text) for p in self.pages)

    @property
    def ocr_pages(self) -> list[int]:
        return [p.page_number for p in self.pages if p.used_ocr]


def safe_cache_filename(
    value: str | None,
    *,
    default: str = "document",
    extension: str = ".pdf",
    max_stem_length: int = 120,
) -> str:
    """Return a stable filename that is valid on Windows/macOS/Linux.

    Source portals frequently use IDs or titles containing characters such as
    ``:`` and ``/``.  Those are valid identifiers but invalid filenames on
    Windows, so every cached public PDF goes through this helper.
    """
    raw = str(value or default).strip() or default
    suffix = extension if extension.startswith(".") else f".{extension}"
    raw_name = Path(raw).name or default
    if raw_name.lower().endswith(suffix.lower()):
        raw_name = raw_name[: -len(suffix)]

    stem = _WINDOWS_INVALID_FILENAME_CHARS.sub("_", raw_name)
    stem = re.sub(r"\s+", " ", stem).strip(" ._")
    if not stem:
        stem = default
    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        stem = f"{stem}_file"

    digest = hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:10]
    if len(stem) > max_stem_length:
        stem = stem[:max_stem_length].rstrip(" ._")
    return f"{stem}_{digest}{suffix}"


def safe_pdf_cache_path(directory: Path, *parts: str | None) -> Path:
    """Build a deterministic, filesystem-safe PDF cache path."""
    raw = "__".join(str(part).strip() for part in parts if part)
    return Path(directory) / safe_cache_filename(raw or "document")


# ── core extraction ────────────────────────────────────────────────────────
def _render_page_to_pil(page: "fitz.Page", dpi: int = OCR_RENDER_DPI) -> Image.Image:
    """Render a single PDF page to a high-DPI PIL image suitable for OCR."""
    zoom = dpi / 72.0  # PDF's intrinsic DPI is 72
    matrix = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=matrix, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _looks_like_pdf(path: Path) -> bool:
    """Έλεγχος magic bytes — προστασία από HTML/κενά αρχεία που σώθηκαν ως .pdf."""
    try:
        with open(path, "rb") as fh:
            return fh.read(5).startswith(b"%PDF")
    except OSError:
        return False


def extract_pdf_text(
    pdf_path: Path | str,
    *,
    max_pages: int = MAX_PAGES,
    max_chars: int = MAX_CHARS_TOTAL,
    enable_ocr: bool = True,
) -> ExtractedDocument:
    """Synchronously extract text from a PDF on disk.

    The OCR fallback is enabled by default and short-circuits cleanly if
    Tesseract is not installed — the function still returns the searchable
    text for the rest of the document.
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(pdf_path)
    if not _looks_like_pdf(pdf_path):
        raise ValueError(
            f"Το αρχείο {pdf_path.name} δεν είναι έγκυρο PDF "
            "(πιθανώς σώθηκε HTML σελίδα ή κατέστη κατεστραμμένο)."
        )

    out = ExtractedDocument(source_path=pdf_path)
    ocr_ok = enable_ocr and ocr_available()

    try:
        doc = fitz.open(str(pdf_path))
    except Exception as exc:
        raise ValueError(
            f"Το αρχείο {pdf_path.name} δεν μπορεί να αναγνωστεί ως PDF: {exc}"
        ) from exc

    with doc:
        out.total_pages = doc.page_count
        page_limit = min(doc.page_count, max_pages)
        if doc.page_count > max_pages:
            out.truncated = True

        chars_so_far = 0
        for index in range(page_limit):
            page = doc.load_page(index)
            text = page.get_text("text") or ""
            text = text.strip()

            used_ocr = False
            if len(text) < OCR_MIN_CHARS_PER_PAGE and ocr_ok:
                try:
                    img = _render_page_to_pil(page)
                    ocr_text = ocr_image(img).strip()
                    if len(ocr_text) > len(text):
                        text = ocr_text
                        used_ocr = True
                except Exception as e:
                    logger.warning(
                        "OCR rendering failed for {} page {}: {}",
                        pdf_path.name, index + 1, e,
                    )

            out.pages.append(
                ExtractedPage(page_number=index + 1, text=text, used_ocr=used_ocr)
            )
            chars_so_far += len(text)
            if chars_so_far >= max_chars:
                out.truncated = True
                break

    if out.ocr_pages:
        logger.info(
            "PDF {}: {} total pages, OCR used on {} page(s)",
            pdf_path.name, out.total_pages, len(out.ocr_pages),
        )
    else:
        logger.debug(
            "PDF {}: {} pages, fully searchable", pdf_path.name, out.total_pages
        )
    return out


async def extract_pdf_text_async(
    pdf_path: Path | str,
    *,
    max_pages: int = MAX_PAGES,
    max_chars: int = MAX_CHARS_TOTAL,
    enable_ocr: bool = True,
) -> ExtractedDocument:
    """Run :func:`extract_pdf_text` in a worker thread."""
    return await asyncio.to_thread(
        extract_pdf_text,
        pdf_path,
        max_pages=max_pages,
        max_chars=max_chars,
        enable_ocr=enable_ocr,
    )


# ── HTTP fetch helper ──────────────────────────────────────────────────────
DEFAULT_HEADERS = {
    "User-Agent": "TenderSense/1.0 (+https://tendersense.gr)",
    "Accept": "application/pdf, */*",
}


async def download_pdf(
    url: str,
    target_path: Path,
    *,
    client: httpx.AsyncClient | None = None,
    timeout: float = 60.0,
) -> Path:
    """Download a remote PDF to ``target_path``.  Idempotent: if the file
    already exists and is non-empty, it is returned as-is.

    Όταν το URL επιστρέφει HTML αντί PDF (π.χ. οι σελίδες view του
    iSupplies), ψάχνει ΜΕΣΑ στο HTML για το πραγματικό link του PDF
    (``/competitions/uploads/{id}/{att}`` ή link με κατάληξη .pdf) και
    κατεβάζει από εκεί — μέχρι 2 ανακατευθύνσεις, χωρίς κύκλους.
    """
    target_path = Path(target_path)
    safe_name = safe_cache_filename(target_path.name)
    if target_path.name != safe_name:
        target_path = target_path.with_name(safe_name)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.exists() and target_path.stat().st_size > 0:
        return target_path

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(
            timeout=timeout,
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
        )

    try:
        current_url = url
        visited: set[str] = set()
        for _attempt in range(3):
            if current_url in visited:
                break
            visited.add(current_url)
            async with client.stream("GET", current_url) as response:
                response.raise_for_status()
                buf = io.BytesIO()
                async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                    buf.write(chunk)
            data = buf.getvalue()
            if data.startswith(b"%PDF"):
                target_path.write_bytes(data)
                return target_path
            # HTML αντί PDF → βρες το πραγματικό link του PDF μέσα στη σελίδα
            fallback = _pdf_link_from_html(data, current_url)
            if not fallback:
                break
            current_url = fallback
        raise ValueError(
            f"Το URL δεν επέστρεψε PDF ({data[:100]!r}) — "
            "πιθανώς η σελίδα απαιτεί σύνδεση ή δεν υπάρχει δημόσιο PDF."
        )
    finally:
        if own_client:
            await client.aclose()

    return target_path


_PDF_LINK_RE = re.compile(
    r"""href=["']([^"']*(?:/uploads/|\.pdf)[^"']*)["']""", re.IGNORECASE)


def _pdf_link_from_html(html: bytes, base_url: str) -> str | None:
    """Εξάγει το link ενός συνημμένου PDF από HTML σελίδα (iSupplies view κτλ)."""
    try:
        if b"<html" not in html[:400].lower():
            return None
        text = html.decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        return None
    for match in _PDF_LINK_RE.finditer(text):
        href = match.group(1)
        if "/uploads/" in href or href.lower().endswith(".pdf"):
            return urljoin(base_url, href)
    return None


async def fetch_and_extract(
    url: str,
    target_path: Path,
    *,
    client: httpx.AsyncClient | None = None,
    enable_ocr: bool = True,
) -> ExtractedDocument:
    """Convenience wrapper: download a PDF and extract its text in one call."""
    path = await download_pdf(url, target_path, client=client)
    return await extract_pdf_text_async(path, enable_ocr=enable_ocr)
