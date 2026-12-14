"""Hardening tests για τον lifecycle reconciler + canary.

Καλύπτουν: (α) τα queries του reconciler στοχεύουν σωστά ληγμένα,
(β) ο canary ανιχνεύει συσσώρευση πάνω από τα thresholds,
(γ) ο canary σιωπά όταν όλα είναι καθαρά (μηδενικοί false positives).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest

from backend.core.crawler.lifecycle import (
    CANARY_ACTIVE_PAST_MAX,
    CANARY_ARCHIVE_LAG_MAX,
    CANARY_STALE_OPPS_MAX,
    canary_problems,
    reconcile_lifecycle,
)


class _Result:
    def __init__(self, n: int) -> None:
        self.modified_count = n


class _Collection:
    def __init__(self, n: int = 0) -> None:
        self.n = n
        self.calls: list[tuple[dict[str, Any], dict[str, Any]]] = []

    async def update_many(self, query: dict[str, Any], update: dict[str, Any]) -> _Result:
        self.calls.append((query, update))
        return _Result(self.n)


class _DB:
    def __init__(self, tenders: int = 0, opps: int = 0, matches: int = 0) -> None:
        self.tenders = _Collection(tenders)
        self.fs_opportunities = _Collection(opps)
        self.matches = _Collection(matches)


class _CountCollection:
    def __init__(self, n: int) -> None:
        self.n = n

    async def count_documents(self, query: dict[str, Any]) -> int:
        assert query, "canary query must not be empty"
        return self.n


async def test_reconcile_closes_only_expired() -> None:
    db = _DB(tenders=5, opps=2, matches=3)
    stats = await reconcile_lifecycle(db)

    assert stats == {"tenders_closed": 5, "opportunities_closed": 2,
                     "matches_archived": 3}

    q, u = db.tenders.calls[0]
    assert q["status"] == "active"
    assert "$lt" in q["deadline"] and isinstance(q["deadline"]["$lt"], datetime)
    assert u["$set"]["status"] == "completed"

    q, u = db.fs_opportunities.calls[0]
    assert q["call_status"] == "open"
    assert u["$set"]["call_status"] == "closed"

    q, u = db.matches.calls[0]
    assert q["user_status"] == "new"
    assert u["$set"]["user_status"] == "superseded"
    assert u["$set"]["superseded_reason"] == "deadline_passed"


async def test_canary_counts_live_db() -> None:
    from backend.core.crawler.lifecycle import lifecycle_canary

    clean = _DB()  # 0 παντού
    clean.tenders, clean.fs_opportunities, clean.matches = (
        _CountCollection(0), _CountCollection(0), _CountCollection(0))
    assert await lifecycle_canary(clean) == []

    dirty = _DB()
    dirty.tenders = _CountCollection(CANARY_ACTIVE_PAST_MAX + 1)
    dirty.fs_opportunities = _CountCollection(0)
    dirty.matches = _CountCollection(0)
    problems = await lifecycle_canary(dirty)
    assert len(problems) == 1 and problems[0][0] == "dq:lifecycle.tenders"


def test_canary_silent_below_thresholds() -> None:
    assert canary_problems({}) == []
    assert canary_problems({
        "active_past": CANARY_ACTIVE_PAST_MAX,
        "stale_open_opportunities": CANARY_STALE_OPPS_MAX,
        "archive_lag_matches": CANARY_ARCHIVE_LAG_MAX,
    }) == []


@pytest.mark.parametrize("key,counts,expected_key", [
    ("active_past", {"active_past": CANARY_ACTIVE_PAST_MAX + 1},
     "dq:lifecycle.tenders"),
    ("opps", {"stale_open_opportunities": CANARY_STALE_OPPS_MAX + 1},
     "dq:lifecycle.opps"),
    ("matches", {"archive_lag_matches": CANARY_ARCHIVE_LAG_MAX + 1},
     "dq:lifecycle.matches"),
])
def test_canary_alerts_above_thresholds(key, counts, expected_key) -> None:
    problems = canary_problems(counts)
    assert len(problems) == 1
    alert_key, name, reason = problems[0]
    assert alert_key == expected_key
    assert name and reason
