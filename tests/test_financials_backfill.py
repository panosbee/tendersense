"""Tests: 📊 Financials backfill — selection (χωρίς done/meta) + statuses."""
from __future__ import annotations

import pytest

from backend.core.investsense import financials_backfill as fb


class _Cur:
    def __init__(self, docs):
        self._docs = list(docs)
        self._i = 0

    def sort(self, *a, **k):  # noqa: ANN002, ANN003
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._i >= len(self._docs):
            raise StopAsyncIteration
        v = self._docs[self._i]
        self._i += 1
        return v


class _Companies:
    def __init__(self, docs):
        self.docs = docs

    def find(self, q=None, proj=None):
        return _Cur(self.docs)


class _Fin:
    def __init__(self, docs):
        self.docs = docs  # [{"afm": ..., "statements": {...}}]

    async def distinct(self, field):
        return [d.get(field) for d in self.docs]

    def find(self, *a, **k):  # noqa: ANN002, ANN003
        return _Cur(self.docs)


class _Meta:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.cur = None
        self.written = []

    async def find(self, *a, **k):  # noqa: ANN002, ANN003
        return _Cur(self.docs)

    async def find_one(self, *a, **k):  # noqa: ANN002, ANN003
        return self.cur

    async def update_one(self, q, upd, upsert=False):  # noqa: ANN001
        if "_id" in q:
            self.cur = upd.get("$set")
        self.written.append(upd.get("$set") or {})

    async def delete_one(self, q):  # noqa: ANN001
        self.cur = None


class _Db(dict):
    pass


@pytest.mark.asyncio
async def test_targets_skip_done_and_no_docs(monkeypatch):
    comps = [
        {"vat": "111111111", "decayed_eur": 900},
        {"vat": "222222222", "decayed_eur": 800},
        {"vat": "333333333", "decayed_eur": 700},
    ]
    meta = _Meta([])
    db = _Db({
        "market_companies": _Companies(comps),
        fb.FINANCIALS: _Fin([{"afm": "111111111", "statements": {"income": {"revenue": 5.0}}}]),
        fb.META: meta,
    })
    targets, examined, _empty = await fb._targets(db, limit=2)
    assert targets == ["222222222", "333333333"]
    assert examined == 3
    assert meta.cur and meta.cur.get("vat") == "333333333"


@pytest.mark.asyncio
async def test_backfill_success(monkeypatch):
    meta = _Meta([])
    db = _Db({fb.META: meta, fb.FINANCIALS: _Fin([]),
              "market_companies": _Companies([])})

    async def fake_targets(_db, limit=fb.BATCH):
        return ["111111111"], 1, set()

    async def fake_analyze(_db, afm, *, force=False):
        return {"found": True, "has_financials": True, "computed": 5,
                "statements": {"income": {"revenue": 123456.0}}}

    monkeypatch.setattr(fb, "_targets", fake_targets)
    monkeypatch.setattr(
        "backend.core.investsense.financials.analyze_company_financials",
        fake_analyze)
    stats = await fb.backfill_batch(db)
    assert stats["ok"] == 1
    assert stats["targets"] == 1
    assert any(w.get("status") == "done" for w in meta.written)


@pytest.mark.asyncio
async def test_backfill_no_docs_writes_meta(monkeypatch):
    meta = _Meta([])
    db = _Db({fb.META: meta, fb.FINANCIALS: _Fin([]),
              "market_companies": _Companies([])})

    async def fake_targets(_db, limit=fb.BATCH):
        return ["999999999"], 1, set()

    async def fake_analyze(_db, afm, *, force=False):
        return {"found": True, "has_financials": False,
                "reason": "Δεν εντοπίστηκαν οικονομικές καταστάσεις."}

    monkeypatch.setattr(fb, "_targets", fake_targets)
    monkeypatch.setattr(
        "backend.core.investsense.financials.analyze_company_financials",
        fake_analyze)
    stats = await fb.backfill_batch(db)
    assert stats["no_docs"] == 1
    assert any(w.get("status") == "no_docs" for w in meta.written)
