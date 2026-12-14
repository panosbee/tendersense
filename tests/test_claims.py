"""Tests for atomic per-row claims."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from backend.core.jobs.claims import (
    claim_batch,
    complete_claims,
    release_claims,
)


class _Coll:
    def __init__(self):
        self.docs: list[dict[str, Any]] = []

    def _matches(self, doc: dict[str, Any], q: dict[str, Any]) -> bool:
        for k, v in q.items():
            if k == "$and":
                return all(self._matches(doc, x) for x in v)
            if k == "$or":
                return any(self._matches(doc, x) for x in v)
            if k == "$nin":
                if doc.get("_id") in v:
                    return False
                continue
            if isinstance(v, dict) and "$lte" in v:
                cur = doc.get(k)
                if cur is None or cur > v["$lte"]:
                    return False
                continue
            if isinstance(v, dict) and "$exists" in v:
                if (k in doc) != v["$exists"]:
                    return False
                continue
            if doc.get(k) != v:
                return False
        return True

    async def find_one_and_update(self, q, update, sort=None, return_document=None):
        rows = [d for d in self.docs if self._matches(d, q)]
        if not rows:
            return None
        rows.sort(key=lambda d: d.get("added_at", 0))
        d = rows[0]
        d.update(update.get("$set", {}))
        for k, v in (update.get("$inc") or {}).items():
            d[k] = d.get(k, 0) + v
        return dict(d)

    async def delete_many(self, q):
        ids = set((q.get("_id") or {}).get("$in") or [])
        owner = q.get("claim_owner")
        self.docs = [d for d in self.docs
                     if d.get("_id") not in ids or d.get("claim_owner") != owner]

        class R:
            deleted_count = 1
        return R()

    async def update_many(self, q, update):
        ids = set((q.get("_id") or {}).get("$in") or [])
        changed = 0
        for d in self.docs:
            if d.get("_id") in ids and d.get("claim_owner") == q.get("claim_owner"):
                for k in (update.get("$unset") or {}):
                    d.pop(k, None)
                changed += 1
        class R:
            modified_count = changed
        return R()


@pytest.mark.asyncio
async def test_claim_is_exclusive_and_completes() -> None:
    coll = _Coll()
    coll.docs = [
        {"_id": 1, "added_at": datetime.now(timezone.utc)},
        {"_id": 2, "added_at": datetime.now(timezone.utc) + timedelta(seconds=1)},
    ]
    first = await claim_batch(coll, {}, owner="w1", limit=1, ttl_sec=60)
    second = await claim_batch(coll, {}, owner="w2", limit=1, ttl_sec=60)
    assert first[0]["_id"] == 1
    assert second[0]["_id"] == 2
    assert await claim_batch(coll, {}, owner="w3", limit=1) == []
    await complete_claims(coll, [first[0]["_id"]], "w1")
    assert len(coll.docs) == 1


@pytest.mark.asyncio
async def test_release_makes_row_claimable() -> None:
    coll = _Coll()
    coll.docs = [{"_id": 1, "added_at": datetime.now(timezone.utc)}]
    rows = await claim_batch(coll, {}, owner="w1", limit=1, ttl_sec=60)
    assert rows
    assert await release_claims(coll, [1], "w1") == 1
    rows2 = await claim_batch(coll, {}, owner="w2", limit=1, ttl_sec=60)
    assert rows2 and rows2[0]["_id"] == 1
