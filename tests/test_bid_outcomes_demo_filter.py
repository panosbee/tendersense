"""Real bid outcomes must not be mixed with seeded demo rows."""
from __future__ import annotations

import asyncio

import backend.db.repositories.bid_outcome_repo as repo


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    async def to_list(self, *args, **kwargs):
        return list(self.docs)


class _Col:
    def __init__(self, docs):
        self.docs = docs

    def _match(self, doc, q):
        for key, value in q.items():
            if key == "demo":
                if doc.get("demo") is True:
                    return False
            elif key == "user_id" and isinstance(value, dict):
                if value.get("$ne") == doc.get("user_id"):
                    return False
            elif doc.get(key) != value:
                return False
        return True

    def find(self, q):
        return _Cursor([d for d in self.docs if self._match(d, q)])

    async def count_documents(self, q):
        return sum(1 for d in self.docs if self._match(d, q))


class _DB:
    def __init__(self, docs):
        self.cols = {"bid_outcomes": _Col(docs)}

    def __getitem__(self, name):
        return self.cols[name]


def test_demo_rows_are_not_counted_or_benchmarked(monkeypatch):
    db = _DB([
        {"user_id": "real", "cpv6": "123456", "won": True, "demo": None},
        {"user_id": "real2", "cpv6": "123456", "won": True, "demo": None},
        {"user_id": "real3", "cpv6": "123456", "won": False, "demo": None},
        {"user_id": "real4", "cpv6": "123456", "won": True, "demo": None},
        {"user_id": "real5", "cpv6": "123456", "won": True, "demo": None},
        {"user_id": "demo", "cpv6": "123456", "won": True, "demo": True},
        {"user_id": "demo2", "cpv6": "123456", "won": False, "demo": True},
    ])
    monkeypatch.setattr(repo, "get_db", lambda: db)
    assert asyncio.run(repo.count_for_user("demo")) == 0
    out = asyncio.run(repo.benchmark_for_cpv("123456", exclude_user="other"))
    assert out["n"] == 5
    assert out["win_rate"] == 0.8
