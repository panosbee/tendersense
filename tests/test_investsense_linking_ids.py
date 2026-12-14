"""Tests: deterministic identifier linking (MIS/ΑΔΑ → project, conf 1.0)."""
from __future__ import annotations

import asyncio

from backend.core.investsense import linking


class _Coll:
    def __init__(self, docs):
        self.docs = docs

    async def find_one(self, query, projection=None):
        for d in self.docs:
            for cond in query.get("$or", []):
                (field, val), = cond.items()
                if val and val in (d.get(field) or []):
                    return d
        return None


class _Db:
    def __init__(self, projects):
        self._p = _Coll(projects)

    def __getitem__(self, name):
        return self._p


def test_link_by_mis() -> None:
    db = _Db([{"key": "ops:123", "mis_codes": ["5229857", "X"],
               "ada_refs": []}])
    out = asyncio.run(linking.link_by_identifiers(db, {"mis": "5229857"}))
    assert out["linked_to_project"] == "ops:123"
    assert out["link_confidence"] == 1.0
    assert out["link_method"] == "identifier"


def test_link_by_ada() -> None:
    db = _Db([{"key": "ops:9", "mis_codes": [],
               "ada_refs": ["9ΩΓΥ465ΧΘΞ-ΠΟΛ"]}])
    out = asyncio.run(
        linking.link_by_identifiers(db, {"ada": "9ΩΓΥ465ΧΘΞ-ΠΟΛ"}))
    assert out["linked_to_project"] == "ops:9"


def test_no_identifiers_returns_none() -> None:
    db = _Db([{"key": "ops:9", "mis_codes": [], "ada_refs": []}])
    assert asyncio.run(
        linking.link_by_identifiers(db, {"title": "X"})) is None


def test_no_match_returns_none() -> None:
    db = _Db([{"key": "ops:9", "mis_codes": ["111"], "ada_refs": []}])
    assert asyncio.run(
        linking.link_by_identifiers(db, {"mis": "999"})) is None


def test_identifier_without_match_skips_title_scorer() -> None:
    """Authoritative MIS χωρίς match → {} — ποτέ title guessing."""
    calls = {"n": 0}

    class _C:
        async def find_one(self, query, projection=None):
            calls["n"] += 1
            return None

        def find(self, *a, **k):
            raise AssertionError("title scorer δεν έπρεπε να τρέξει!")

    class _D:
        def __getitem__(self, name):
            return _C()

    out = asyncio.run(linking.link_signal(
        _D(), {"mis": "999", "title": "ΚΑΠΟΙΟ ΕΡΓΟ"}))
    assert out == {}
    assert calls["n"] == 1


def test_no_identifier_uses_title_scorer() -> None:
    """Χωρίς identifier → πέφτει στον title scorer (find)."""
    called = {"find": 0}

    class _C:
        async def find_one(self, query, projection=None):
            return None

        def find(self, *a, **k):
            called["find"] += 1

            class _Cur:
                def limit(self, n):
                    return self

                def __aiter__(self):
                    return self

                async def __anext__(self):
                    raise StopAsyncIteration

            return _Cur()

    class _D:
        def __getitem__(self, name):
            return _C()

    out = asyncio.run(linking.link_signal(
        _D(), {"title": "ΚΑΠΟΙΟ ΕΡΓΟ", "source": "eg"}))
    assert out == {}
    assert called["find"] == 1


class _BCursor:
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


class _BSignals:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, *a, **k):
        return _BCursor([d for d in self.docs
                         if "link_checked_at" not in d
                         and "linked_to_project" not in d])

    async def update_one(self, query, update):
        for d in self.docs:
            if d["_id"] == query["_id"]:
                d.update(update.get("$set", {}))
                return type("R", (), {"modified_count": 1})()


class _BDb:
    def __init__(self, docs):
        self.coll = _BSignals(docs)

    def __getitem__(self, name):
        return self.coll


def test_backfill_marks_skipped_and_terminates(monkeypatch) -> None:
    """Skipped → link_checked_at → το επόμενο batch ΔΕΝ τα ξαναπιάνει."""
    docs = [{"_id": i, "title": f"T{i}"} for i in range(3)]
    db = _BDb(docs)

    async def no_link(db_, signal, **k):
        return {}

    monkeypatch.setattr(linking, "link_signal", no_link)
    first = asyncio.run(linking.backfill_links(db))
    assert first["checked"] == 3 and first["skipped"] == 3
    second = asyncio.run(linking.backfill_links(db))
    assert second["checked"] == 0  # τερματισμός — όχι ατέρμων βρόχος!


def test_link_signal_llm_pick(monkeypatch) -> None:
    """🤖 LLM tier: διαλέγει έργο από candidates (link_method=llm)."""
    from backend.core.investsense import intel

    class _C:
        async def find_one(self, query, projection=None):
            return None

        async def update_one(self, *a, **k):
            return None

        def find(self, *a, **k):
            class _Cur:
                def __init__(self):
                    self._items = [
                        {"key": "ops:1", "canonical_title": "ΕΡΓΟ Α",
                         "stage_history": [], "authorities": ["ΔΗΜΟΣ Χ"],
                         "budget_current": 1000.0},
                        {"key": "ops:2", "canonical_title": "ΕΡΓΟ Β",
                         "stage_history": [], "authorities": ["ΔΗΜΟΣ Υ"],
                         "budget_current": 2000.0},
                    ]

                def limit(self, n):
                    return self

                def __aiter__(self):
                    return self

                async def __anext__(self):
                    if self._items:
                        return self._items.pop(0)
                    raise StopAsyncIteration

            return _Cur()

    class _D:
        def __getitem__(self, name):
            return _C()

    async def fake_pick(target, candidates, *, task="gemi", many=False):
        assert task == "project" and many is False
        assert len(candidates) == 2
        return {"pick_index": 1, "pick": candidates[1],
                "reason": "idios foreas + antikeimeno"}

    monkeypatch.setattr(intel, "llm_pick", fake_pick)
    out = asyncio.run(linking.link_signal(
        _D(), {"title": "ΝΕΟ ΕΡΓΟ ΔΗΜΟΥ Υ"}, use_llm=True))
    assert out["linked_to_project"] == "ops:2"
    assert out["link_method"] == "llm"
    assert out["link_confidence"] == 0.9


def test_link_signal_llm_down_uses_deterministic(monkeypatch) -> None:
    from backend.core.investsense import intel

    class _C:
        async def find_one(self, query, projection=None):
            return None

        async def update_one(self, *a, **k):
            return None

        def find(self, *a, **k):
            class _Cur:
                def limit(self, n):
                    return self

                def __aiter__(self):
                    return self

                async def __anext__(self):
                    raise StopAsyncIteration

            return _Cur()

    class _D:
        def __getitem__(self, name):
            return _C()

    async def fake_pick(*a, **k):
        return None

    monkeypatch.setattr(intel, "llm_pick", fake_pick)
    out = asyncio.run(linking.link_signal(
        _D(), {"title": "ΚΑΠΟΙΟ ΕΡΓΟ"}, use_llm=True))
    assert out.get("link_method") != "llm"
