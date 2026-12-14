"""Session security: token_version (logout revocation) + legacy compatibility."""
from __future__ import annotations

from backend.deps import token_version_ok
from backend.security import create_access_token, decode_token


def test_token_carries_token_version():
    token, _ = create_access_token("user-1", token_version=7)
    payload = decode_token(token)
    assert payload["sub"] == "user-1"
    assert payload["tv"] == 7


def test_token_version_matches_and_mismatches():
    payload = {"sub": "u", "tv": 3}
    assert token_version_ok(payload, {"token_version": 3}) is True
    assert token_version_ok(payload, {"token_version": 4}) is False
    assert token_version_ok(payload, {}) is False


def test_legacy_token_without_tv_only_valid_at_zero():
    legacy = {"sub": "u"}
    assert token_version_ok(legacy, {}) is True
    assert token_version_ok(legacy, {"token_version": 0}) is True
    assert token_version_ok(legacy, {"token_version": 1}) is False


def test_access_token_supports_short_ttl():
    token, ttl = create_access_token("user-1", ttl_minutes=15)
    payload = decode_token(token)
    assert 800 <= int(ttl) <= 910
    assert payload["exp"] - payload["iat"] == ttl
