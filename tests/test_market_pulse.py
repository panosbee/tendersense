"""Tests — Market Pulse & Predictions: license filter + φρέσκα δεδομένα.

Φιξ 15/9: τα sweeps έψαχναν {"active": True} (ανύπαρκτο πεδίο) → sticky
briefs/προβλέψεις για εβδομάδες. Εδώ κλειδώνουμε το σωστό φίλτρο.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.core.agent import market_pulse as mp
from backend.core.agent import predictions as pr


class FakeCursor:
    def __init__(self, docs):
        self.docs = docs

    def __aiter__(self):
        self._it = iter(self.docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class FakeUsers:
    def __init__(self, docs):
        self.docs = docs
        self.last_query: dict = {}

    def find(self, q=None, projection=None):
        self.last_query = q or {}
        out = []
        now = datetime.now(timezone.utc)
        for d in self.docs:
            if q is None:
                out.append(d)
                continue
            if d.get("license_status") != q.get("license_status"):
                continue
            exp = d.get("license_expires_at")
            if exp is None or exp > now:
                out.append(d)
        return FakeCursor(out)


@pytest.fixture
def fake_users(monkeypatch):
    users = FakeUsers([
        {"_id": "u1", "license_status": "active",
         "license_expires_at": datetime.now(timezone.utc) + timedelta(days=5)},
        {"_id": "u2", "license_status": "expired",
         "license_expires_at": datetime.now(timezone.utc) - timedelta(days=5)},
        {"_id": "u3", "license_status": "active",
         "license_expires_at": datetime.now(timezone.utc) - timedelta(days=1)},
        {"_id": "u4", "license_status": "active", "license_expires_at": None},
    ])

    class DB:
        def __init__(self):
            self.users = users

        def __getitem__(self, name):
            return users

    monkeypatch.setattr(mp, "get_db", lambda: DB())
    monkeypatch.setattr(pr, "get_db", lambda: DB())
    return users


@pytest.mark.asyncio
async def test_pulse_sweep_license_filter(fake_users, monkeypatch):
    monkeypatch.setattr(mp.get_settings(), "perception_enabled", True, raising=False)

    seen: list[str] = []

    async def fake_build(uid):
        seen.append(str(uid))
        return True

    monkeypatch.setattr(mp, "build_market_pulse_for_user", fake_build)
    await mp.sweep_market_pulse()
    # ΜΟΝΟ u1 (λήγει μελλοντικά) + u4 (χωρίς ημερομηνία) — όχι u2/u3
    assert set(seen) == {"u1", "u4"}


@pytest.mark.asyncio
async def test_hypotheses_sweep_license_filter(fake_users, monkeypatch):
    monkeypatch.setattr(pr.get_settings(), "perception_enabled", True, raising=False)

    async def fake_brent(days=31):
        return {"latest": 100.0, "change_pct_30d": 20.0,
                "last_date": "2026-09-12", "change_1d_pct": 1.0,
                "url": "https://fred.example"}

    from backend.core.agent import market_pulse as mp_mod

    monkeypatch.setattr(mp_mod, "fetch_brent", fake_brent)
    monkeypatch.setattr(mp_mod, "fetch_fred_basket", lambda: _empty())
    monkeypatch.setattr(mp_mod, "fetch_geopolitics", lambda: _empty())

    created_for: list[str] = []

    async def fake_create(**kw):
        created_for.append(str(kw["user_id"]))
        return False  # δεν γράφουμε events στο test

    monkeypatch.setattr(pr, "create_prediction", fake_create)

    class FakeLLM:
        class chat:
            class completions:
                @staticmethod
                async def create(**kw):
                    return SimpleNamespace(choices=[SimpleNamespace(
                        message=SimpleNamespace(content='{"statement": "x", "probability": 0.6}'))])

    monkeypatch.setattr(pr, "get_llm_client", lambda: FakeLLM())
    out = await pr.sweep_hypotheses()
    assert out.get("created") == 0  # fake_create επιστρέφει False
    assert set(created_for) == {"u1", "u4"}  # ΠΟΤΕ expired/ληγμένα


async def _empty():
    return []


# ── agent_events: daily dedup (φιξ sticky brief) ──────────────────────────

class FakeEventsCol:
    def __init__(self):
        self.docs: list[dict] = []

    async def update_one(self, filt, update, upsert=False):
        for d in self.docs:
            if d.get("user_id") != filt.get("user_id") or d.get("kind") != filt.get("kind"):
                continue
            if filt.get("tender_id") is not None:
                if d.get("tender_id") == filt.get("tender_id"):
                    return SimpleNamespace(upserted_id=None)
            else:
                gte = (filt.get("created_at") or {}).get("$gte")
                if gte and d.get("created_at") and d["created_at"] >= gte:
                    return SimpleNamespace(upserted_id=None)
        self.docs.append(dict(update["$setOnInsert"]))
        return SimpleNamespace(upserted_id="new")


@pytest.mark.asyncio
async def test_daily_event_rewrites_next_day(monkeypatch):
    """Το market pulse πρέπει να ΞΑΝΑΓΡΑΦΕΤΑΙ κάθε μέρα — όχι sticky."""
    from backend.core.agent import agent_events as ae

    col = FakeEventsCol()
    monkeypatch.setattr(ae, "get_db", lambda: {"agent_events": col})

    ok1 = await ae.create_event(
        user_id="u1", kind="market_pulse", level="context",
        text="brief ημέρας 1", evidence=[{"type": "url", "ref": "https://x"}])
    assert ok1 is True

    # Ίδια μέρα → dedup
    ok2 = await ae.create_event(
        user_id="u1", kind="market_pulse", level="context",
        text="brief ημέρας 1 (2η κλήση)", evidence=[{"type": "url", "ref": "https://x"}])
    assert ok2 is False
    assert len(col.docs) == 1

    # Χθες → η επόμενη μέρα ΠΡΕΠΕΙ να γράψει νέο event (το bug: δεν έγραφε)
    col.docs[0]["created_at"] = datetime.now(timezone.utc) - timedelta(days=1)
    ok3 = await ae.create_event(
        user_id="u1", kind="market_pulse", level="context",
        text="brief ημέρας 2", evidence=[{"type": "url", "ref": "https://x"}])
    assert ok3 is True
    assert len(col.docs) == 2
    assert col.docs[1]["text"] == "brief ημέρας 2"


@pytest.mark.asyncio
async def test_tender_event_still_dedups_forever(monkeypatch):
    """Events δεμένα με tender: ένα για πάντα (δεν σπάσαμε τη συμπεριφορά)."""
    from backend.core.agent import agent_events as ae

    col = FakeEventsCol()
    monkeypatch.setattr(ae, "get_db", lambda: {"agent_events": col})
    tid = "t1"
    ok1 = await ae.create_event(
        user_id="u1", kind="deadline_alert", level="context",
        text="alert", evidence=[{"type": "url", "ref": "https://x"}], tender_id=tid)
    assert ok1 is True
    col.docs[0]["created_at"] = datetime.now(timezone.utc) - timedelta(days=10)
    ok2 = await ae.create_event(
        user_id="u1", kind="deadline_alert", level="context",
        text="alert 2", evidence=[{"type": "url", "ref": "https://x"}], tender_id=tid)
    assert ok2 is False
    assert len(col.docs) == 1
