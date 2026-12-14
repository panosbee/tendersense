"""Test: partial extraction από truncated triage JSON (flash early-stop)."""
from __future__ import annotations

from backend.core.ai.match_gate import _parse_triage_response


def test_valid_json_parses_normally():
    content = '{"results":{"c000":[true,"γάντια"],"c001":[false,"καύσιμα"]}}'
    out = _parse_triage_response(content)
    assert out["c000"] == (True, "γάντια")
    assert out["c001"] == (False, "καύσιμα")


def test_truncated_json_partial_recovery():
    # Το flash κόβεται στη μέση (finish=stop) — τα πλήρη entries σώζονται.
    content = ('{"results":{"c000":[false,"ασαφής τίτλος"],'
               '"c001":[true,"ανάπτυξη λογισμικού"],'
               '"c002":[false,"υλικό Η/Υ"],'
               '"c003":[true,"συντήρηση λογισμ')
    out = _parse_triage_response(content)
    assert out["c000"] == (False, "ασαφής τίτλος")
    assert out["c001"] == (True, "ανάπτυξη λογισμικού")
    assert out["c002"] == (False, "υλικό Η/Υ")
    assert "c003" not in out  # ημιτελές → fail-open στο gate


def test_completely_broken_raises():
    import pytest

    with pytest.raises(Exception):
        _parse_triage_response("not json at all {")


def test_partial_with_escaped_quotes():
    content = '{"results":{"c010":[true,"υπηρεσίες \\"cloud\\" δικτύου"],"c011":[fa'
    out = _parse_triage_response(content)
    assert out["c010"][0] is True
    assert "cloud" in out["c010"][1]
