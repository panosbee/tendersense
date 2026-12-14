"""TTL cache in-process — για ακριβά read endpoints (radar/tenders κ.λπ.).

Per-worker (κάθε gunicorn worker έχει το δικό του) — αποδεκτό: με 60s TTL
το hit rate παραμένει υψηλό για polling. Zero dependencies, bounded size.
"""
from __future__ import annotations

import time
from typing import Any

_CACHE: dict[str, tuple[float, Any]] = {}
_MAX_ENTRIES = 400


def ttl_get(key: str) -> Any | None:
    entry = _CACHE.get(key)
    if entry is None:
        return None
    expires_at, value = entry
    if expires_at < time.monotonic():
        _CACHE.pop(key, None)
        return None
    return value


def ttl_set(key: str, value: Any, ttl_sec: float) -> None:
    if len(_CACHE) >= _MAX_ENTRIES:
        now = time.monotonic()
        expired = [k for k, (exp, _v) in _CACHE.items() if exp < now]
        for k in expired:
            _CACHE.pop(k, None)
        if len(_CACHE) >= _MAX_ENTRIES:
            oldest = sorted(_CACHE.items(), key=lambda kv: kv[1][0])
            for k, _ in oldest[: _MAX_ENTRIES // 4]:
                _CACHE.pop(k, None)
    _CACHE[key] = (time.monotonic() + ttl_sec, value)


def ttl_cache_clear() -> None:
    _CACHE.clear()
