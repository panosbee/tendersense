"""Tests: official CPV index (resolve/validation — χωρίς regex inference)."""
from backend.core.ingestion.official_cpv import (
    cpv_prefixes,
    is_valid_cpv,
    label_for,
    load_index,
    resolve_cpv,
)


def test_index_loaded():
    index = load_index()
    assert len(index) > 9000
    assert "72000000" in index


def test_resolve_exact():
    assert resolve_cpv("72240000") == "72240000"
    assert resolve_cpv("72240000-9") == "72240000"


def test_resolve_root():
    assert resolve_cpv("72") == "72000000"
    assert resolve_cpv("7224") == "72240000"


def test_resolve_invalid():
    assert resolve_cpv("99999999") is None
    assert resolve_cpv("") is None
    assert resolve_cpv("1") is None


def test_is_valid():
    assert is_valid_cpv("72000000")
    assert not is_valid_cpv("12345678")
    assert not is_valid_cpv(None)


def test_prefixes_include_divisions():
    prefixes = cpv_prefixes()
    assert "72" in prefixes and "7224" in prefixes


def test_label_for():
    assert "πληροφορ" in label_for("72000000").lower()
