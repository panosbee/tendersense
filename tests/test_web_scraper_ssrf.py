import asyncio

import pytest

from backend.core.ingestion import web_scraper


class _Client:
    async def get(self, *args, **kwargs):
        raise AssertionError("must not fetch")


def test_fetch_blocks_private_host(monkeypatch):
    monkeypatch.setattr(web_scraper, "_host_is_public", lambda url: False)
    with pytest.raises(ValueError):
        asyncio.run(web_scraper._fetch(_Client(), "http://127.0.0.1/"))
