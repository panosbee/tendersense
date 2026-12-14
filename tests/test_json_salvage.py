"""Tests: Salvage truncated JSON (pure — το bug της Nova!)."""
from __future__ import annotations

from backend.core.ai.json_utils import _salvage_truncated, loads_lenient


def test_truncated_json_salvages_complete_fields() -> None:
    broken = '{"summary_gr": "Διεθνής διαγωνισμός", "should_participate": true, "decision_rationale": "καλό fit", "sections": [{"t": "κομμένο'
    out = _salvage_truncated(broken)
    assert out is not None
    assert out["summary_gr"] == "Διεθνής διαγωνισμός"
    assert out["should_participate"] is True


def test_truncated_first_field_returns_none() -> None:
    assert _salvage_truncated('{"summary": "μόνο αυτό και κόπηκε') is None


def test_complete_json_not_salvaged() -> None:
    assert _salvage_truncated('{"a": 1}') is None


def test_loads_lenient_uses_salvage() -> None:
    out = loads_lenient('{"a": 1, "b": "κομμένο χωρίς κλείσιμο')
    assert out == {"a": 1}


def test_nested_commas_not_treated_as_top_level() -> None:
    broken = '{"a": {"x": 1, "y": 2}, "b": "κόπηκε'
    out = _salvage_truncated(broken)
    assert out == {"a": {"x": 1, "y": 2}}
