"""Unit tests for the AI-gate parsing helpers (no LLM calls)."""
from __future__ import annotations

import pytest

from backend.core.ai.match_gate import (
    _normalize_decision,
    _normalize_risk,
    _parse_batch_llm_response,
    _safe_parse_json,
    _try_salvage_truncated_json,
)


class TestSafeParseJson:
    def test_plain_json(self):
        assert _safe_parse_json('{"a": 1}') == {"a": 1}

    def test_markdown_fence(self):
        assert _safe_parse_json('```json\n{"a": 1}\n```') == {"a": 1}

    def test_bare_fence(self):
        assert _safe_parse_json('```\n{"a": 1}\n```') == {"a": 1}

    def test_truncated_salvages(self):
        raw = '{"decision": "compatible", "confidence": 0.85, "reason": "Αντιστοιχ'
        parsed = _safe_parse_json(raw)
        assert parsed["decision"] == "compatible"

    def test_garbage_raises(self):
        with pytest.raises((ValueError, TypeError, KeyError)):
            _safe_parse_json("not json at all")


class TestSalvage:
    def test_comma_inside_string_ignored(self):
        raw = '{"reason": "a, b", "decision": "compatible", '
        result = _try_salvage_truncated_json(raw)
        assert result is not None
        assert result["reason"] == "a, b"

    def test_no_comma_returns_none(self):
        assert _try_salvage_truncated_json('{"decision": "compatibl') is None

    def test_non_object_returns_none(self):
        assert _try_salvage_truncated_json('["a", "b') is None


class TestNormalizeDecision:
    def test_canonical_passthrough(self):
        assert _normalize_decision("compatible") == "compatible"
        assert _normalize_decision("possible_equivalent") == "possible_equivalent"
        assert _normalize_decision("incompatible") == "incompatible"

    def test_aliases(self):
        assert _normalize_decision("match") == "compatible"
        assert _normalize_decision("accepted") == "compatible"
        assert _normalize_decision("rejected") == "incompatible"
        assert _normalize_decision("no_match") == "incompatible"
        assert _normalize_decision("partial") == "possible_equivalent"

    def test_unknown_fails_closed(self):
        assert _normalize_decision("???") == "incompatible"


class TestNormalizeRisk:
    def test_values(self):
        assert _normalize_risk("high") == "high"
        assert _normalize_risk("medium") == "medium"
        assert _normalize_risk("low") == "low"
        assert _normalize_risk("unknown") == "medium"


class TestParseBatchResponse:
    def test_dict_form(self):
        result = _parse_batch_llm_response(
            '{"results": {"c000": ["compatible", 0.9, "r", "low"]}}'
        )
        items = {r.candidate_id: r for r in result.results}
        assert items["c000"].decision == "compatible"
        assert items["c000"].confidence == 0.9

    def test_array_form(self):
        result = _parse_batch_llm_response(
            '{"results": {"c000": {"decision": "incompatible", "confidence": 0.1}}}'
        )
        items = {r.candidate_id: r for r in result.results}
        assert items["c000"].decision == "incompatible"
        assert items["c000"].confidence == 0.1

    def test_invalid_raises(self):
        with pytest.raises((ValueError, TypeError, KeyError)):
            _parse_batch_llm_response("garbage")
