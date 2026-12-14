from __future__ import annotations

import io
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from backend.config import get_settings

ALLOWED = {".pdf", ".docx", ".xlsx", ".xml"}
ZIP_TYPES = {".docx", ".xlsx"}


class UploadRejected(ValueError):
    pass


def _pdf_ok(data: bytes) -> bool:
    return b"%PDF-" in data[:1024]


def _zip_ok(filename: str, data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if not infos:
                raise UploadRejected(f"Κενό αρχείο: {filename}")
            total = 0
            limit = max(1, int(get_settings().ingestion_max_uncompressed_mb)) * 1024 * 1024
            for info in infos:
                total += max(0, int(info.file_size))
                if info.file_size > limit:
                    raise UploadRejected(f"Πιθανό zip bomb στο {filename}")
                if info.compress_size and info.file_size / max(1, info.compress_size) > 200:
                    raise UploadRejected(f"Μη ασφαλής συμπίεση στο {filename}")
            if total > limit:
                raise UploadRejected(f"Το {filename} υπερβαίνει το όριο αποσυμπίεσης")
            names = set(archive.namelist())
            if "[Content_Types].xml" not in names:
                raise UploadRejected(f"Μη έγκυρο Office αρχείο: {filename}")
    except zipfile.BadZipFile as exc:
        raise UploadRejected(f"Μη έγκυρο αρχείο {filename}") from exc


def _xml_ok(filename: str, data: bytes) -> None:
    head = data[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        raise UploadRejected(f"Μη επιτρεπτό DTD/entity στο {filename}")
    try:
        ET.fromstring(data)
    except Exception as exc:  # noqa: BLE001
        raise UploadRejected(f"Μη έγκυρο XML: {filename}") from exc


def validate_upload(filename: str, data: bytes) -> None:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise UploadRejected(f"Μη υποστηριζόμενος τύπος: {filename}")
    if not data:
        raise UploadRejected(f"Κενό αρχείο: {filename}")
    if suffix == ".pdf" and not _pdf_ok(data):
        raise UploadRejected(f"Το {filename} δεν είναι έγκυρο PDF")
    if suffix in ZIP_TYPES:
        _zip_ok(filename, data)
    if suffix == ".xml":
        _xml_ok(filename, data)
