"""Tests: GEMI autopilot _parse_items (official CPV validation)."""
import json

from backend.core.ingestion.gemi_autopilot import _parse_items


def _raw(items):
    return json.dumps(items, ensure_ascii=False)


def test_valid_cpv_kept_and_normalized():
    out = _parse_items(_raw([{
        "name": "Υπηρεσίες ανάπτυξης λογισμικού", "kind": "service",
        "cpv_codes": ["72200000-7", "72"],
    }]))
    # 72000000 = division root → απορρίπτεται (generic· το AI θα το καλύψει)
    assert out[0]["cpv_codes"] == ["72200000"]


def test_invalid_cpv_dropped():
    out = _parse_items(_raw([{
        "name": "Άγνωστη υπηρεσία", "cpv_codes": ["99999999", "123"],
    }]))
    assert out[0]["cpv_codes"] == []


def test_empty_items_skipped():
    assert _parse_items(_raw([{"name": "x"}])) == []


def test_bad_json_returns_empty():
    assert _parse_items("not json") == []


def test_keywords_and_description_kept():
    out = _parse_items(_raw([{
        "name": "Υπηρεσίες cloud", "description": "μεταφορά στο cloud",
        "keywords": ["cloud", "migration"],
    }]))
    assert out[0]["keywords"] == ["cloud", "migration"]
    assert "cloud" in out[0]["description"]
