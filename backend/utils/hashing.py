"""File hashing + atomic save helpers."""
from __future__ import annotations

import hashlib
from pathlib import Path


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sharded_path(root: Path, sha256: str, ext: str = "") -> Path:
    """Path like root/ab/cd/ef.../<sha>.ext"""
    a, b = sha256[:2], sha256[2:4]
    name = sha256 + (ext if ext.startswith(".") else f".{ext}" if ext else "")
    return root / a / b / name


def save_bytes_sharded(root: Path, data: bytes, ext: str = "") -> tuple[str, Path]:
    digest = sha256_bytes(data)
    p = sharded_path(root, digest, ext)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_bytes(data)
    return digest, p
