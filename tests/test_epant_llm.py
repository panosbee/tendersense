"""Tests: LLM party extraction (νέο δόγμα) — mock LLM + fallback."""
from __future__ import annotations

import asyncio

from backend.core.investsense import epant_llm as X


def test_clean_name() -> None:
    assert X._clean_name("  «ΜΥΤΙΛΗΝΑΙΟΣ Α.Ε.»  ") == "ΜΥΤΙΛΗΝΑΙΟΣ Α.Ε."
    assert X._clean_name("null") is None
    assert X._clean_name(None) is None
    assert X._clean_name(" - ") is None


class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)


class _Resp:
    def __init__(self, content):
        self.choices = [_Choice(content)]


class _Completions:
    def __init__(self, content):
        self.content = content
        self.captured: dict = {}

    async def create(self, **kwargs):
        self.captured.update(kwargs)
        return _Resp(self.content)


class _Client:
    def __init__(self, content):
        self.completions = _Completions(content)
        self.chat = type("_Chat", (), {"completions": self.completions})()


def test_llm_extract_batches_and_indexes(monkeypatch) -> None:
    client = _Client(
        '{"0": {"buyer": "ΜΥΤΙΛΗΝΑΙΟΣ", "target": "VOLTERRA", '
        '"kind": "acquisition"}, '
        '"1": {"buyer": null, "target": "EFA ENERGY", "kind": "acquisition"}}')
    monkeypatch.setattr(X, "get_llm_client", lambda: client)
    out = asyncio.run(X.llm_extract_parties(["t0", "t1", "t2"]))
    assert out[0]["buyer"] == "ΜΥΤΙΛΗΝΑΙΟΣ"
    assert out[1]["target"] == "EFA ENERGY"
    assert 2 not in out  # εκτός εύρους index → αγνοείται
    user_msg = client.completions.captured["messages"][1]["content"]
    assert "0. t0" in user_msg and "2. t2" in user_msg
    assert client.completions.captured["temperature"] == 0.0


class _Cursor:
    def __init__(self, items):
        self._it = iter(items)

    def limit(self, n):
        return self

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None


class _Coll:
    def __init__(self, docs):
        self.docs = docs
        self.updates: list[dict] = []

    def find(self, query, projection=None, *a, **k):
        return _Cursor(self.docs)

    async def update_one(self, query, update):
        self.updates.append(update["$set"])
        for d in self.docs:
            if d["_id"] == query["_id"]:
                d.update(update["$set"])


class _Db:
    def __init__(self, docs):
        self.coll = _Coll(docs)

    def __getitem__(self, name):
        return self.coll


def test_backfill_uses_llm_and_marks_source(monkeypatch) -> None:
    docs = [
        {"_id": 1, "title": "ΑΠΟΚΤΗΣΗ ΤΗΣ VOLTERRA ΑΠΟ ΤΗ ΜΥΤΙΛΗΝΑΙΟΣ"},
        {"_id": 2, "title": "Απόκτηση ... από την Profarm επί των Pharma"},
    ]
    db = _Db(docs)

    async def fake_llm(titles):
        return {0: {"buyer": "ΜΥΤΙΛΗΝΑΙΟΣ", "target": "VOLTERRA"}}

    monkeypatch.setattr(X, "llm_extract_parties", fake_llm)

    import backend.core.investsense.sources.epant as ep
    monkeypatch.setattr(ep, "split_parties",
                        lambda t: {"buyer": "Profarm", "target": "Pharma"})
    stats = asyncio.run(X.backfill_epant_parties(db))
    assert stats["checked"] == 2
    assert stats["llm"] == 1
    assert stats["fallback"] == 1
    assert db.coll.docs[0]["parties_source"] == "llm"
    assert db.coll.docs[0]["target"] == "VOLTERRA"
    assert db.coll.docs[1]["parties_source"] == "fallback"
    assert db.coll.docs[1]["buyer"] == "Profarm"


def test_backfill_falls_back_on_llm_failure(monkeypatch) -> None:
    docs = [{"_id": 1, "title": "ΑΠΟΚΤΗΣΗ X ΑΠΟ ΤΗ Y"}]
    db = _Db(docs)

    async def boom(titles):
        raise RuntimeError("api down")

    monkeypatch.setattr(X, "llm_extract_parties", boom)

    import backend.core.investsense.sources.epant as ep
    monkeypatch.setattr(ep, "split_parties",
                        lambda t: {"buyer": "Y", "target": "X"})
    stats = asyncio.run(X.backfill_epant_parties(db))
    assert stats["failed_batches"] == 1
    assert stats["fallback"] == 1
    assert db.coll.docs[0]["buyer"] == "Y"
