"""Tests: 🔑 API keys & credits (hash-only storage, atomic spend)."""
from __future__ import annotations

import pytest

from backend.core.investsense import api_keys as ak


class _Cur:
    def __init__(self, docs):
        self._docs = list(docs)
        self._i = 0

    def sort(self, *a, **k):  # noqa: ANN002, ANN003
        return self

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._i >= len(self._docs):
            raise StopAsyncIteration
        v = self._docs[self._i]
        self._i += 1
        return v


class _Col:
    def __init__(self):
        self.docs = []

    async def insert_one(self, doc):
        self.docs.append(dict(doc))

    def find(self, *a, **k):  # noqa: ANN002, ANN003
        return _Cur(self.docs)

    async def find_one(self, q, proj=None):
        for d in self.docs:
            if all(d.get(k) == v for k, v in (q or {}).items()
                   if not isinstance(v, dict)):
                return d
        return None

    async def update_one(self, q, upd, upsert=False):
        for d in self.docs:
            if all(d.get(k) == v for k, v in (q or {}).items()
                   if not isinstance(v, dict)):
                d.update({k: v for k, v in (upd.get("$set") or {}).items()})
                if "$inc" in upd:
                    for k, v in upd["$inc"].items():
                        d[k] = int(d.get(k) or 0) + int(v)
                class _R:
                    modified_count = 1
                return _R()
        if upsert:
            self.docs.append({**q, **(upd.get("$setOnInsert") or {})})
            class _R:
                modified_count = 0
            return _R()

        class _R:  # noqa: N801
            modified_count = 0
        return _R()

    async def find_one_and_update(self, q, upd, return_document=True,
                                  upsert=False):
        for d in self.docs:
            ok = True
            for k, v in (q or {}).items():
                if isinstance(v, dict):
                    if "$gt" in v and not (float(d.get(k) or 0) > v["$gt"]):
                        ok = False
                elif d.get(k) != v:
                    ok = False
            if ok:
                if "$inc" in upd:
                    for k, v in upd["$inc"].items():
                        d[k] = int(d.get(k) or 0) + int(v)
                d.update(upd.get("$set") or {})
                return d
        if upsert:
            d = {**q, **(upd.get("$setOnInsert") or {})}
            self.docs.append(d)
            return d
        return None


class _Db(dict):
    pass


def _db():
    return _Db({"api_keys": _Col(), "org_api_credits": _Col()})


@pytest.mark.asyncio
async def test_create_key_hash_only():
    db = _db()
    out = await ak.create_key(db, "org1", name="demo")
    assert out["key"].startswith("ts_")
    assert out["credits"] == ak.STARTER_CREDITS
    stored = db["api_keys"].docs[0]
    assert stored["key_hash"] == ak._hash(out["key"])
    assert "key" not in stored  # raw NEVER stored!


@pytest.mark.asyncio
async def test_spend_atomic_and_limits():
    db = _db()
    out = await ak.create_key(db, "org1")
    raw = out["key"]
    r1 = await ak.spend(db, raw)
    assert r1["ok"] is True and r1["credits"] == ak.STARTER_CREDITS - 1
    # μηδένισε
    db["org_api_credits"].docs[0]["balance"] = 0
    r2 = await ak.spend(db, raw)
    assert r2["ok"] is False and r2["error"] == "no_credits"
    r3 = await ak.spend(db, "ts_wrong")
    assert r3["ok"] is False and r3["error"] == "invalid_key"


@pytest.mark.asyncio
async def test_top_up_and_peek():
    db = _db()
    out = await ak.create_key(db, "org1")
    bal = await ak.top_up(db, "org1", 500)
    assert bal == ak.STARTER_CREDITS + 500
    ctx = await ak.peek_key(db, out["key"])
    assert ctx and ctx["credits"] == bal


@pytest.mark.asyncio
async def test_revoke_blocks_spend():
    db = _db()
    out = await ak.create_key(db, "org1")
    await ak.revoke_key(db, "org1", out["prefix"])
    r = await ak.spend(db, out["key"])
    assert r["ok"] is False
