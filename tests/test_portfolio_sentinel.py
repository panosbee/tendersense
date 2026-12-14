"""Tests — Portfolio Sentinel: pure + sweep (fake DB)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.core.market_graph import sentinel as sn

NOW = datetime(2026, 10, 15, tzinfo=UTC)


# ── pure ─────────────────────────────────────────────────────────────────


def test_persons_hash_stable_and_sensitive():
    p1 = [{"name": "Α", "role": "CEO", "pct": None},
          {"name": "Β", "role": "Μέτοχος", "pct": 40.0}]
    p2 = list(reversed(p1))  # order-independent
    assert sn.persons_hash(p1) == sn.persons_hash(p2)
    p3 = [{"name": "Α", "role": "CEO", "pct": None},
          {"name": "Β", "role": "Μέτοχος", "pct": 60.0}]  # άλλαξε %
    assert sn.persons_hash(p1) != sn.persons_hash(p3)
    assert sn.persons_hash(None) == sn.persons_hash([])
    assert len(sn.persons_hash(p1)) == 32


def test_assess_activity_rules():
    drop = sn.assess_activity(5_000, 100_000, 1, 4)
    assert drop and drop["kind"] == "activity_drop"
    assert drop["severity"] == "high"
    rise = sn.assess_activity(300_000, 100_000, 6, 4)
    assert rise and rise["kind"] == "activity_rise"
    assert sn.assess_activity(90_000, 100_000, 4, 4) is None  # flat
    assert sn.assess_activity(0, 5_000, 0, 1) is None  # κάτω από base
    assert sn.assess_activity(5_000, 100_000, 0, 1) is None  # n_prev<2


def test_build_alert_dedup_key():
    a = sn.build_alert(vat="111", company="X",
                       sig={"kind": "activity_drop", "bucket": "2026-10"},
                       now=NOW)
    b = sn.build_alert(vat="111", company="X",
                       sig={"kind": "activity_drop", "bucket": "2026-10"},
                       now=NOW)
    assert a["dedup_key"] == b["dedup_key"]
    c = sn.build_alert(vat="111", company="X",
                       sig={"kind": "new_partner", "key": "111:222"},
                       now=NOW)
    assert c["dedup_key"] != a["dedup_key"]


# ── sweep (fake DB) ──────────────────────────────────────────────────────


class _Cur:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, *a, **kw):
        return self

    def limit(self, *a, **kw):
        return self

    def __aiter__(self):
        self._it = iter(self._docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class _CompaniesCol:
    def __init__(self, docs):
        self.docs = docs
        self.updates = []

    def find(self, query=None, projection=None, **kw):
        if query and query.get("monitored") is True:
            return _Cur([d for d in self.docs if d.get("monitored")])
        return _Cur(self.docs)

    async def find_one(self, query, projection=None, **kw):
        return None

    async def update_one(self, query, update, upsert=False, **kw):
        self.updates.append((query, update))
        return SimpleNamespace(modified_count=1)


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.bulk_ops = []
        self.upserts = []

    def find(self, query=None, projection=None, **kw):
        return _Cur(self.docs)

    async def find_one(self, query, projection=None, **kw):
        return self.docs[0] if self.docs else None

    async def bulk_write(self, ops, ordered=False):
        self.bulk_ops.extend(ops)
        return SimpleNamespace(upserted_count=len(ops), modified_count=0)

    async def update_one(self, query, update, upsert=False, **kw):
        self.upserts.append((query, update))
        return SimpleNamespace(upserted_id="x", modified_count=1)


class _ContractsCol:
    def __init__(self, rows):
        self.rows = rows

    def aggregate(self, pipeline, **kw):
        return _Cur(self.rows)


class _Db(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


@pytest.mark.asyncio
async def test_run_sentinel_end_to_end(monkeypatch):
    now = datetime.now(UTC)
    last_week = now - timedelta(days=7)

    companies = _CompaniesCol([
        {"vat": "111", "name": "BYTE COMPUTER",
         "gemi": {"found": True,
                  "persons": [{"name": "ΝΕΟΣ ΔΙΕΥΘΥΝΩΝ", "role": "CEO",
                               "pct": None}],
                  "persons_hash": "diaforetiko_palia"},
         "sanctions": {"hit": True,
                       "entries": [{"name": "BAD ENTITY"}]},
         "monitored": True},
        {"vat": "222", "name": "ΚΑΘΑΡΗ", "monitored": True},
        {"vat": "333", "name": "OXI MONITORED"},
    ])
    # 111: πτώση (90μ: 5k vs 100k), 222: καθαρή σταθερή
    contracts = _ContractsCol([
        {"_id": "111", "eur_cur": 5_000.0, "eur_prev": 100_000.0,
         "n_cur": 1, "n_prev": 4},
        {"_id": "222", "eur_cur": 50_000.0, "eur_prev": 50_000.0,
         "n_cur": 2, "n_prev": 2},
    ])
    edges = _Col([
        {"relation": "PARTNERED_WITH", "src_key": "111",
         "src_label": "BYTE", "dst_key": "999", "dst_label": "SINGLE MEMBER",
         "first_at": now - timedelta(days=2)},
    ])
    alerts_col = _Col()
    state = _Col([{"_id": "state", "last_at": last_week}])
    db = _Db({
        "market_companies": companies,
        "kimdis_contracts": contracts,
        "market_graph_edges": edges,
        "portfolio_alerts": alerts_col,
        "portfolio_sentinel_state": state,
    })
    monkeypatch.setattr(sn, "get_db", lambda: db)

    stats = await sn.run_sentinel()
    assert stats["monitored"] == 2
    kinds = {op._doc["$setOnInsert"]["kind"] for op in alerts_col.bulk_ops
             if hasattr(op, "_doc")}
    assert "activity_drop" in kinds
    assert "new_partner" in kinds
    assert "ownership_change" in kinds
    assert "sanctions_hit" in kinds

    # baseline update: hash + alerted_at
    upd_keys = [u[1].get("$set", {}) for u in companies.updates]
    assert any("gemi.persons_hash" in u for u in upd_keys)
    assert any("sanctions.alerted_at" in u for u in upd_keys)
    # state updated
    assert state.upserts and state.upserts[0][0] == {"_id": "state"}


@pytest.mark.asyncio
async def test_run_sentinel_dry_run(monkeypatch):
    companies = _CompaniesCol([
        {"vat": "111", "name": "X",
         "gemi": {"found": True,
                  "persons": [{"name": "A"}],
                  "persons_hash": "diaforetiko"},
         "monitored": True}])
    contracts = _ContractsCol(
        [{"_id": "111", "eur_cur": 0.0, "eur_prev": 100_000.0,
          "n_cur": 0, "n_prev": 5}])
    alerts_col = _Col()
    db = _Db({
        "market_companies": companies,
        "kimdis_contracts": contracts,
        "market_graph_edges": _Col(),
        "portfolio_alerts": alerts_col,
        "portfolio_sentinel_state": _Col(),
    })
    monkeypatch.setattr(sn, "get_db", lambda: db)

    stats = await sn.run_sentinel(dry_run=True)
    assert stats["alerts"] >= 1 and "sample" in stats
    assert alerts_col.bulk_ops == []
    assert companies.updates == []
