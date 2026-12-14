"""Tests για τη γέφυρα CPV (normalization, labels, graceful degradation)."""
from __future__ import annotations

import pytest

from backend.core.ai import cpv_names


def _reset() -> None:
    cpv_names._CACHE.clear()
    cpv_names._LOADED = False


def test_normalize_strips_check_digit() -> None:
    assert cpv_names.normalize("35121700-5") == "35121700"
    assert cpv_names.normalize("03000000") == "03000000"
    assert cpv_names.normalize("") == ""
    assert cpv_names.normalize(None) == ""


def test_label_for_before_cache_is_empty() -> None:
    _reset()
    assert cpv_names.label_for("35121700-5") == ""


def test_format_codes_with_and_without_labels() -> None:
    _reset()
    cpv_names._CACHE["35121700"] = "Πυροσβεστικά οχήματα"
    out = cpv_names.format_codes(["35121700-5", "99999999"])
    assert out == "35121700-5 (Πυροσβεστικά οχήματα), 99999999"


@pytest.mark.asyncio
async def test_ensure_cache_loads_from_db(monkeypatch) -> None:
    class _Cursor:
        def __init__(self, docs):  # noqa: ANN001
            self._docs = docs

        async def to_list(self, length):  # noqa: ANN001
            return self._docs

    class _Coll:
        def find(self, flt, proj):  # noqa: ANN001
            return _Cursor([
                {"code": "03000000", "description_el": "Αγροτικά", "description_en": "Agri"},
                {"code": "03100000-2", "description_el": "", "description_en": "Horticulture"},
                {"code": "", "description_el": "χωρίς κωδικό"},
            ])

    class _DB:
        cpv_codes = _Coll()

    _reset()
    monkeypatch.setattr(cpv_names, "get_db", lambda: _DB())
    await cpv_names.ensure_cpv_cache()
    assert cpv_names.label_for("03000000") == "Αγροτικά"
    # check digit normalization + fallback σε αγγλικό όταν λείπει το ελληνικό
    assert cpv_names.label_for("03100000-2") == "Horticulture"
    _reset()


@pytest.mark.asyncio
async def test_ensure_cache_fails_open(monkeypatch) -> None:
    """DB σφάλμα → κενός cache, κανένα exception, σκέτοι κωδικοί."""
    def _boom():
        raise RuntimeError("db down")

    _reset()
    monkeypatch.setattr(cpv_names, "get_db", _boom)
    await cpv_names.ensure_cpv_cache()
    assert cpv_names.format_codes(["35121700-5"]) == "35121700-5"
    _reset()
