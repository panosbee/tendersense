"""Tests για nav badges (per-user, honest counts + freshness)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.api.nav import badge_counts


class _Coll:
    def __init__(self, n: int = 0, doc: dict | None = None) -> None:
        self.n = n
        self.doc = doc or {}
        self.queries: list[dict] = []
        self.find_queries: list[tuple] = []

    async def count_documents(self, query: dict) -> int:
        self.queries.append(query)
        return self.n

    async def find_one(self, query, projection=None, sort=None):  # noqa: ANN001
        self.find_queries.append((query, projection, tuple(sort or ())))
        return self.doc


class _DB(dict):
    pass


@pytest.mark.asyncio
async def test_badge_counts_counts_user_drafts_and_freshness() -> None:
    drafts = _Coll(3)
    watchlist = _Coll(5)
    projects = _Coll(doc={"last_seen": datetime(2026, 9, 24, 12, 28, tzinfo=timezone.utc)})
    db = _DB({"drafts": drafts, "watchlist_feed": watchlist, "projects": projects})
    out = await badge_counts(db, "user-1")
    assert out["today_drafts"] == 3
    assert out["watchlist_unread"] == 5
    assert out["data_updated_at"] == "2026-09-24T12:28:00+00:00"
    assert drafts.queries == [{"user_id": "user-1"}]
    assert watchlist.queries == [{"user_id": "user-1", "read": False}]
    assert projects.find_queries[0][2] == (("last_seen", -1),)


@pytest.mark.asyncio
async def test_badge_counts_zero_when_no_drafts() -> None:
    db = _DB({"drafts": _Coll(0), "watchlist_feed": _Coll(0), "projects": _Coll()})
    out = await badge_counts(db, "user-2")
    assert out["today_drafts"] == 0
    assert out["watchlist_unread"] == 0
    assert out["data_updated_at"] is None
