"""Async HTTP client used by all crawlers.

Provides:
- A single shared `httpx.AsyncClient` per `(base_url, user_agent)` pair to keep
  HTTP/2 connections alive (cheaper, faster, also more polite).
- Tenacity-powered retries with exponential backoff for transient errors.
- A simple per-host token bucket so we never hammer a small portal.
"""
from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator
from urllib.parse import urlparse

import httpx
from loguru import logger
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from backend.config import get_settings


# ── Per-host rate limiter ────────────────────────────────────────────────────
class _HostRateLimiter:
    """Minimum interval between two requests towards the same host."""

    def __init__(self, min_interval_sec: float) -> None:
        self.min_interval = max(0.0, min_interval_sec)
        self._last: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def wait(self, host: str) -> None:
        if self.min_interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            last = self._last.get(host, 0.0)
            wait_for = self.min_interval - (now - last)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last[host] = time.monotonic()


_settings = get_settings()
_rate_limiter = _HostRateLimiter(_settings.crawler_rate_limit_sec)
_clients: dict[str, httpx.AsyncClient] = {}
_clients_lock = asyncio.Lock()


def _client_key(base_url: str) -> str:
    p = urlparse(base_url)
    return f"{p.scheme}://{p.netloc}"


async def _get_client(base_url: str) -> httpx.AsyncClient:
    key = _client_key(base_url)
    async with _clients_lock:
        client = _clients.get(key)
        if client is None or client.is_closed:
            settings = get_settings()
            client = httpx.AsyncClient(
                base_url=key,
                http2=True,
                timeout=httpx.Timeout(settings.crawler_request_timeout, connect=10.0),
                follow_redirects=True,
                headers={
                    "User-Agent": settings.crawler_user_agent,
                    "Accept-Language": "el,en;q=0.8",
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                },
                limits=httpx.Limits(
                    max_connections=settings.crawler_max_concurrent * 4,
                    max_keepalive_connections=settings.crawler_max_concurrent * 2,
                ),
            )
            _clients[key] = client
    return client


async def close_all_clients() -> None:
    async with _clients_lock:
        for c in _clients.values():
            await c.aclose()
        _clients.clear()


# ── Retry helpers ────────────────────────────────────────────────────────────
_RETRYABLE = (
    httpx.ConnectError,
    httpx.ReadTimeout,
    httpx.WriteTimeout,
    httpx.PoolTimeout,
    httpx.RemoteProtocolError,
)


def _retryer() -> AsyncRetrying:
    settings = get_settings()
    return AsyncRetrying(
        stop=stop_after_attempt(settings.crawler_max_retries),
        wait=wait_exponential(multiplier=1.0, min=1.0, max=10.0),
        retry=retry_if_exception_type(_RETRYABLE),
        reraise=True,
    )


async def request(
    method: str,
    url: str,
    *,
    base_url: str | None = None,
    cookies: httpx.Cookies | dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    data: dict[str, object] | str | bytes | None = None,
    params: dict[str, object] | None = None,
) -> httpx.Response:
    """Polite, retried HTTP request. `url` may be absolute or relative when
    `base_url` is provided."""
    target_base = base_url if base_url else url
    client = await _get_client(target_base)
    host = urlparse(target_base).netloc
    await _rate_limiter.wait(host)

    async for attempt in _retryer():
        with attempt:
            resp = await client.request(
                method, url, cookies=cookies, headers=headers, data=data, params=params
            )
            # Retry on 5xx + 429
            if resp.status_code in (429, 500, 502, 503, 504):
                logger.warning(
                    "Retryable HTTP {} on {} {}", resp.status_code, method, url
                )
                raise httpx.RemoteProtocolError(
                    f"HTTP {resp.status_code}", request=resp.request
                )
            return resp
    # Should never reach here — tenacity reraises
    raise RuntimeError("unreachable")


async def get(
    url: str, *, base_url: str | None = None, **kw: object
) -> httpx.Response:
    return await request("GET", url, base_url=base_url, **kw)


async def post(
    url: str, *, base_url: str | None = None, **kw: object
) -> httpx.Response:
    return await request("POST", url, base_url=base_url, **kw)


@asynccontextmanager
async def session_for(base_url: str) -> AsyncIterator[httpx.AsyncClient]:
    """Yield the shared client for a host (cookies persist across calls)."""
    client = await _get_client(base_url)
    yield client
