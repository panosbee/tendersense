"""Cross-platform Tesseract OCR wrapper.

Auto-detects the Tesseract binary on Windows / Linux / macOS, supports
greek + english out of the box, and falls back gracefully if the binary is
missing (the caller can still run pdfplumber-only extraction).
"""
from __future__ import annotations

import os
import shutil
import sys
from functools import lru_cache
from pathlib import Path

import pytesseract
from loguru import logger

# Languages used for every OCR call.  ``ell`` covers modern Greek, ``eng``
# covers latin abbreviations / product codes / mixed-language text that is
# common inside Greek public-procurement PDFs.
DEFAULT_LANGS = "ell+eng"

# Page-segmentation mode 6 = "Assume a single uniform block of text".  Best
# default for procurement PDFs which are mostly long flowing text with the
# occasional table.
DEFAULT_PSM = 6


def _windows_candidates() -> list[Path]:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    return [
        Path(pf86) / "Tesseract-OCR" / "tesseract.exe",
        Path(pf) / "Tesseract-OCR" / "tesseract.exe",
        Path(local) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
        Path(local) / "Tesseract-OCR" / "tesseract.exe",
    ]


def _posix_candidates() -> list[Path]:
    return [
        Path("/usr/bin/tesseract"),
        Path("/usr/local/bin/tesseract"),
        Path("/opt/homebrew/bin/tesseract"),
    ]


@lru_cache(maxsize=1)
def detect_tesseract() -> str | None:
    """Return the path to the Tesseract binary, or ``None`` if not found.

    Resolution order:
        1. ``TESSERACT_CMD`` environment variable (explicit override).
        2. ``shutil.which("tesseract")`` (PATH).
        3. Per-OS standard install locations.
    """
    explicit = os.environ.get("TESSERACT_CMD")
    if explicit and Path(explicit).exists():
        return explicit

    on_path = shutil.which("tesseract")
    if on_path:
        return on_path

    candidates = (
        _windows_candidates() if sys.platform.startswith("win") else _posix_candidates()
    )
    for c in candidates:
        if c.exists():
            return str(c)

    return None


@lru_cache(maxsize=1)
def is_available() -> bool:
    """Check whether OCR is usable at runtime.

    Side effect: configures pytesseract's ``tesseract_cmd`` if a binary was
    found.  Logged once per process.
    """
    binary = detect_tesseract()
    if binary is None:
        logger.warning(
            "Tesseract binary not found. OCR will be disabled. "
            "Install from https://github.com/UB-Mannheim/tesseract/wiki "
            "(Windows) or `apt install tesseract-ocr tesseract-ocr-ell` (Linux)."
        )
        return False

    pytesseract.pytesseract.tesseract_cmd = binary
    try:
        version = pytesseract.get_tesseract_version()
    except Exception as e:
        logger.warning("Tesseract present at {} but unusable: {}", binary, e)
        return False

    try:
        langs = pytesseract.get_languages(config="")
    except Exception:
        langs = []
    has_greek = "ell" in langs
    if not has_greek:
        logger.warning(
            "Tesseract {} found at {} but the Greek language pack ('ell') is "
            "missing.  Download ell.traineddata from "
            "https://github.com/tesseract-ocr/tessdata_best and place it in "
            "the tessdata directory next to the binary.",
            version, binary,
        )
    else:
        logger.info(
            "Tesseract {} ready at {} (langs include 'ell').", version, binary
        )
    return has_greek


def ocr_image(
    image,
    *,
    langs: str = DEFAULT_LANGS,
    psm: int = DEFAULT_PSM,
) -> str:
    """Run Tesseract on a PIL.Image and return the extracted text."""
    if not is_available():
        return ""
    config = f"--psm {psm} --oem 1"
    try:
        return pytesseract.image_to_string(image, lang=langs, config=config)
    except Exception as e:
        logger.warning("OCR failed: {}", e)
        return ""
