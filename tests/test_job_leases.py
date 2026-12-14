"""Tests — DB leases (cross-worker locks) με fake Mongo + rematch skip."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from backend.core.jobs import leases


class _DeleteResult:
    def __init__(self, deleted: int):
        self.deleted_count = deleted


class _FakeColl:
    def __init__(self) -> None:
        self.docs: dict[tuple, dict] = {}

    async def find_one_and_update(self, query, update, upsert=False, return_document=True):
        key = (query["namespace"], query["key"])
        now = datetime.now(timezone.utc)
        doc = self.docs.get(key)
        if doc is not None:
            exp = doc.get("expires_at")
            if exp is not None and exp > now:
                return None  # κρατείται από ενεργό lease
        self.docs[key] = dict(update["$set"])
        return dict(self.docs[key])

    async def delete_one(self, query):
        key = (query["namespace"], query["key"])
        doc = self.docs.get(key)
        if doc and doc.get("owner") == query["owner"]:
            del self.docs[key]
            return _DeleteResult(1)
        return _DeleteResult(0)


def _patch_db():
    fake = _FakeColl()
    return fake, patch.object(leases, "get_db", lambda: {"job_leases": fake})


def test_acquire_conflict_and_release() -> None:
    fake, patcher = _patch_db()
    with patcher:
        async def main():
            assert await leases.acquire_lease("ns", "k", ttl_sec=60, owner="A") is True
            assert await leases.acquire_lease("ns", "k", ttl_sec=60, owner="B") is False
            await leases.release_lease("ns", "k", "B")  # λάθος owner — no-op
            assert await leases.acquire_lease("ns", "k", ttl_sec=60, owner="C") is False
            await leases.release_lease("ns", "k", "A")
            assert await leases.acquire_lease("ns", "k", ttl_sec=60, owner="D") is True
        asyncio.run(main())


def test_expired_lease_is_taken_over() -> None:
    fake, patcher = _patch_db()
    with patcher:
        async def main():
            assert await leases.acquire_lease("ns", "user1", ttl_sec=60, owner="A") is True
            fake.docs[("ns", "user1")]["expires_at"] = (
                datetime.now(timezone.utc) - timedelta(seconds=5))
            assert await leases.acquire_lease("ns", "user1", ttl_sec=60, owner="B") is True
            assert fake.docs[("ns", "user1")]["owner"] == "B"
        asyncio.run(main())


def test_rematch_skips_when_lease_held() -> None:
    from backend.core.matching import service as matching_service

    async def main():
        with patch("backend.core.jobs.leases.acquire_lease", new=AsyncMock(return_value=False)), \
                patch("backend.core.matching.rematch_window.rematch_window_open", return_value=True), \
                patch.object(matching_service, "_rematch_user_locked", new=AsyncMock()) as inner:
            result = await matching_service.rematch_user("507f1f77bcf86cd799439011")
        assert result.get("skipped") == "already_running"
        inner.assert_not_called()

    asyncio.run(main())
