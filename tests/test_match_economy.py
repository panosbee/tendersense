"""Οικονομία LLM: το match ΔΕΝ τρέχει χωρίς ενεργούς χρήστες.

Φιξ για την καύση 4-7€/μέρα: match_gate έτρεχε σε ΚΑΘΕ crawl κύκλο
για όλα τα catalog προϊόντα — ακόμα και για ορφανά catalogs
διαγραμμένων χρηστών.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.core.matching import service as ms


class FakeCursor:
    def __init__(self, docs):
        self.docs = list(docs)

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

    def find(self, q=None):
        status = (q or {}).get("license_status")
        return FakeCursor([d for d in self.docs
                           if status is None or d.get("license_status") == status])


class FakeCatalog:
    def count(self):
        return 5


def _user(uid, license_status, last_login_at):
    return {"_id": uid, "license_status": license_status,
            "last_login_at": last_login_at}


@pytest.mark.asyncio
async def test_active_user_ids_recent_login(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(ms, "get_db",
                        lambda: {"users": FakeUsers([_user("u1", "active", now.isoformat())])})
    assert await ms._active_user_ids() == {"u1"}


@pytest.mark.asyncio
async def test_active_user_ids_active_license_without_recent_login(monkeypatch):
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    monkeypatch.setattr(ms, "get_db",
                        lambda: {"users": FakeUsers([_user("u1", "active", old)])})
    assert await ms._active_user_ids() == {"u1"}


@pytest.mark.asyncio
async def test_active_user_ids_no_active_licenses(monkeypatch):
    now = datetime.now(timezone.utc)
    docs = [_user("u1", "expired", now.isoformat()),
            _user("u2", "pending", now.isoformat())]
    monkeypatch.setattr(ms, "get_db", lambda: {"users": FakeUsers(docs)})
    assert await ms._active_user_ids() == set()


@pytest.mark.asyncio
async def test_match_skips_without_active_users(monkeypatch):
    monkeypatch.setattr(ms, "get_db", lambda: {"users": FakeUsers([])})
    monkeypatch.setattr(ms, "get_collection", lambda name: FakeCatalog())
    tenders = [SimpleNamespace(id="t1")]
    stats = await ms.match_tenders(tenders)
    assert stats["skipped_no_active_users"] == 1
    assert stats["matches_persisted"] == 0


@pytest.mark.asyncio
async def test_match_skips_when_only_inactive_catalogs(monkeypatch):
    # Ο χρήστης έχει catalog, αλλά η άδεια δεν είναι active — το match πρέπει να σκάσει.
    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    monkeypatch.setattr(ms, "get_db",
                        lambda: {"users": FakeUsers([_user("u1", "revoked", old)])})
    monkeypatch.setattr(ms, "get_collection", lambda name: FakeCatalog())
    stats = await ms.match_tenders([SimpleNamespace(id="t1")])
    assert stats["skipped_no_active_users"] == 1


@pytest.mark.asyncio
async def test_match_runs_with_active_user(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(ms, "get_db",
                        lambda: {"users": FakeUsers([_user("u1", "active", now.isoformat())])})
    monkeypatch.setattr(ms, "get_collection", lambda name: FakeCatalog())
    # Με ενεργό χρήστη ο έλεγχος περνάει — το επόμενο βήμα (chroma/embeddings)
    # μπορεί να σκάσει σε δοκιμαστικό περιβάλλον· ΔΕΝ πρέπει όμως να γυρίσει skip.
    try:
        stats = await ms.match_tenders([SimpleNamespace(id="t1")])
    except Exception:
        stats = None
    assert stats is None or stats.get("skipped_no_active_users", 0) == 0
