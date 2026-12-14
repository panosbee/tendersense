"""Unit tests for content-addressed storage helpers."""
from __future__ import annotations

from pathlib import Path

from backend.utils.hashing import save_bytes_sharded, sha256_bytes, sharded_path


def test_sha256_hex():
    assert sha256_bytes(b"abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_sharded_path_layout():
    digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    p = sharded_path(Path("root"), digest, ".pdf")
    assert p == Path("root") / "ba" / "78" / f"{digest}.pdf"


def test_save_bytes_sharded_dedup(tmp_path: Path):
    data = b"test payload"
    digest, path = save_bytes_sharded(tmp_path, data, ".txt")
    assert path.exists()
    assert path.read_bytes() == data
    digest2, path2 = save_bytes_sharded(tmp_path, data, ".txt")
    assert digest == digest2
    assert path == path2
