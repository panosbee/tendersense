"""Tests: Timeline ωρίμανσης — events, sorting, current stage, project merge."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from bson import ObjectId

from backend.core.investsense import timeline as tl


def test_stage_label() -> None:
    assert tl.stage_label("environmental_permit") == "Περιβαλλοντική άδεια (ΑΕΠΟ)"
    assert tl.stage_label("tendered") == "Δημοπρατήθηκε"
    assert tl.stage_label(None) == "—"
    assert tl.stage_label("unknown_stage") == "unknown_stage"


def test_signal_event_uses_observed_at_then_first_seen() -> None:
    d = datetime(2026, 6, 1, tzinfo=timezone.utc)
    ev = tl._signal_event({"_id": ObjectId(), "title": "X",
                           "stage": "announced", "observed_at": d})
    assert ev["date"] == d.isoformat()
    assert ev["kind"] == "signal" and ev["primary"] is False
    ev2 = tl._signal_event({"first_seen": d, "stage": "planning"})
    assert ev2["date"] == d.isoformat()


def test_merge_sort_chronological_none_last() -> None:
    events = [
        {"date": "2026-05-01", "stage": "announced"},
        {"date": None, "stage": "planning"},
        {"date": "2026-03-01", "stage": "feasibility"},
    ]
    out = tl._merge_sort(events)
    assert [e.get("date") for e in out] == ["2026-03-01", "2026-05-01", None]


def test_current_stage_most_mature() -> None:
    events = [{"stage": "announced"}, {"stage": "environmental_permit"},
              {"stage": "planning"}]
    assert tl._current_stage(events) == "environmental_permit"
    assert tl._current_stage([{"stage": "bogus"}]) is None


class _Cursor:
    def __init__(self, items):
        self._it = iter(items)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None

    def limit(self, n):
        return self


class _Coll:
    def __init__(self, docs=None, one=None):
        self.docs = docs or []
        self.one = one

    async def find_one(self, query):
        return self.one

    def find(self, query, *a, **k):
        return _Cursor(self.docs)


class _Db:
    def __init__(self, project, siblings):
        self._p = _Coll(one=project)
        self._s = _Coll(docs=siblings)

    def __getitem__(self, name):
        return self._p if name == "projects" else self._s


def test_build_timeline_no_project() -> None:
    sig = {"_id": ObjectId(), "title": "ΑΕΠΟ X",
           "stage": "environmental_permit",
           "observed_at": datetime(2026, 6, 1, tzinfo=timezone.utc)}
    out = asyncio.run(tl.build_timeline(_Db(None, []), sig))
    assert out["project_key"] is None
    assert out["count"] == 1
    assert out["current_stage"] == "environmental_permit"


def test_build_timeline_merges_project_and_siblings() -> None:
    sig = {"_id": ObjectId(), "title": "Signal A", "stage": "announced",
           "observed_at": datetime(2026, 2, 1, tzinfo=timezone.utc),
           "linked_to_project": "proj-1"}
    sib = {"_id": ObjectId(), "title": "Signal B", "stage": "included",
           "observed_at": datetime(2026, 4, 1, tzinfo=timezone.utc),
           "linked_to_project": "proj-1"}
    project = {"key": "proj-1", "canonical_title": "Το Έργο",
               "stage_history": [
                   {"stage": "tendered",
                    "date": datetime(2026, 5, 1, tzinfo=timezone.utc),
                    "title": "Διαγωνισμός", "source": "tenders",
                    "source_id": "123"},
               ]}
    out = asyncio.run(tl.build_timeline(_Db(project, [sib]), sig))
    assert out["project_key"] == "proj-1"
    assert out["project_title"] == "Το Έργο"
    assert out["count"] == 3
    assert out["current_stage"] == "tendered"
    assert [e["kind"] for e in out["events"]] == ["signal", "signal", "tender"]
    assert out["events"][0]["primary"] is True
    dates = [e["date"] for e in out["events"]]
    assert dates == sorted(dates)
