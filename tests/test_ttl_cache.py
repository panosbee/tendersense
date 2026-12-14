"""Tests για το in-process TTL cache."""
from __future__ import annotations

import time

from backend.core import ttl_cache


def _reset() -> None:
    ttl_cache.ttl_cache_clear()


def test_set_get_within_ttl() -> None:
    _reset()
    ttl_cache.ttl_set("k", {"v": 1}, 60)
    assert ttl_cache.ttl_get("k") == {"v": 1}
    _reset()


def test_expired_returns_none() -> None:
    _reset()
    ttl_cache.ttl_set("k", "v", 0.01)
    time.sleep(0.02)
    assert ttl_cache.ttl_get("k") is None
    _reset()


def test_missing_key_none() -> None:
    _reset()
    assert ttl_cache.ttl_get("nope") is None


def test_bounded_eviction() -> None:
    _reset()
    for i in range(ttl_cache._MAX_ENTRIES + 120):
        ttl_cache.ttl_set(f"k{i}", i, 60)
    assert len(ttl_cache._CACHE) <= ttl_cache._MAX_ENTRIES
    # Πρόσφατα entries επιζούν
    assert ttl_cache.ttl_get(f"k{ttl_cache._MAX_ENTRIES + 119}") is not None
    _reset()
