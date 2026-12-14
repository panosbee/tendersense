"""Tests: InvestSense linking — auto/queue/silent + backfill."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from bson import ObjectId

from backend.core.investsense import linking


class _Cursor:
    def __init__(self, items):
        self._items = list(items)

    def limit(self, n):
        self._items = self._items[:n]
        return self

    def __aiter__(self):
        self._it = iter(self._items)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None


def _regex_match(value: str, rx: str) -> bool:
    import re

    return bool(re.search(rx, str(value or ""), re.I))


class _Coll:
    def __init__(self):
        self.docs = []

    async def find_one(self, query, projection=None, *a, **k):
        for d in self.docs:
            if all(d.get(k2) == v for k2, v in query.items()
                   if not isinstance(v, dict)):
                return dict(d)
        return None

    def find(self, query=None, projection=None, *a, **k):
        q = query or {}
        out = []
        for d in self.docs:
            if "$or" in q:
                ok = False
                for cond in q["$or"]:
                    for field, spec in cond.items():
                        val = d.get("canonical_title") if field == "canonical_title" else None
                        if field == "stage_history.title":
                            val = " ".join(
                                s.get("title", "")
                                for s in (d.get("stage_history") or []))
                        if val and _regex_match(val, spec.get("$regex", "")):
                            ok = True
                if not ok:
                    continue
            out.append(dict(d))
        return _Cursor(out)

    async def update_one(self, query, update, upsert=False):
        for d in self.docs:
            if all(d.get(k2) == v for k2, v in query.items()):
                for op, fields in update.items():
                    if op == "$set":
                        d.update(fields)
                return SimpleNamespace(modified_count=1)
        if upsert:
            new = dict(query)
            new.update(update.get("$set", {}))
            new.setdefault("_id", ObjectId())
            self.docs.append(new)
            return SimpleNamespace(modified_count=0,
                                   upserted_id=new["_id"])
        return SimpleNamespace(modified_count=0)


class _Db:
    def __init__(self):
        self._c: dict[str, _Coll] = {}

    def __getitem__(self, name):
        return self._c.setdefault(name, _Coll())


_TITLE = "Νέο Αντικαρκινικό Νοσοκομείο Θεσσαλονίκης μέσω ΣΔΙΤ"


def test_auto_link_on_perfect_match():
    db = _Db()
    db["projects"].docs.append({
        "key": "PROJ:1", "canonical_title": _TITLE,
        "authorities": ["Μονάδα ΣΔΙΤ"], "stage_history": [],
    })
    signal = {"source_id": "s1", "title": _TITLE, "authority": "Μονάδα ΣΔΙΤ"}
    link = asyncio.run(linking.link_signal(db, signal))
    assert link["linked_to_project"] == "PROJ:1"
    assert link["link_confidence"] == 1.0


def test_queue_zone_without_authority():
    db = _Db()
    db["projects"].docs.append({
        "key": "PROJ:2",
        "canonical_title": "Νέο Αντικαρκινικό Νοσοκομείο Θεσσαλονίκης",
        "authorities": ["Υπουργείο Υγείας"], "stage_history": [],
    })
    signal = {"source_id": "s2", "title": _TITLE, "authority": "Μονάδα ΣΔΙΤ"}
    link = asyncio.run(linking.link_signal(db, signal))
    assert link.get("linked_to_project") == "QUEUE"
    assert 0.60 <= link["link_confidence"] <= 0.80
    queued = db["project_review_queue"].docs
    assert queued and queued[0]["source"] == "invest_signal"


def test_silent_when_weak():
    db = _Db()
    db["projects"].docs.append({
        "key": "PROJ:3", "canonical_title": "Καθαρισμός κτιρίων Δήμου",
        "authorities": [], "stage_history": [],
    })
    signal = {"source_id": "s3", "title": _TITLE, "authority": "Μονάδα ΣΔΙΤ"}
    link = asyncio.run(linking.link_signal(db, signal))
    assert link == {}


def test_no_candidates():
    db = _Db()
    signal = {"source_id": "s4", "title": _TITLE, "authority": "Μονάδα ΣΔΙΤ"}
    assert asyncio.run(linking.link_signal(db, signal)) == {}
    assert asyncio.run(linking.link_signal(db, {"title": ""})) == {}


def test_backfill_links_existing():
    db = _Db()
    db["projects"].docs.append({
        "key": "PROJ:9", "canonical_title": _TITLE,
        "authorities": ["Μονάδα ΣΔΙΤ"], "stage_history": [],
    })
    db["invest_signals"].docs.append({
        "_id": ObjectId(), "source_id": "b1", "title": _TITLE,
        "authority": "Μονάδα ΣΔΙΤ",
        "project_key": None,
    })
    stats = asyncio.run(linking.backfill_links(db))
    assert stats["checked"] == 1
    assert stats["linked"] == 1
