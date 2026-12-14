"""Tenant isolation: τα agent reports είναι ΜΟΝΟ του τρέχοντος χρήστη."""
from __future__ import annotations

import asyncio

from bson import ObjectId

from backend.core.agents import service
from backend.db.repositories import agent_report_repo

TID = ObjectId()
UID = ObjectId()


class _EmptyCursor:
    def sort(self, *args, **kwargs):
        return self

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


class _Coll:
    def __init__(self, captured):
        self.captured = captured

    def find(self, query, *args, **kwargs):
        self.captured.update(query)
        return _EmptyCursor()


class _DB:
    def __init__(self, captured):
        self.captured = captured

    def __getitem__(self, name):
        return _Coll(self.captured)


def test_repo_reports_filter_by_user(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(agent_report_repo, "get_db",
                        lambda: _DB(captured))
    asyncio.run(agent_report_repo.list_reports_for_tender(
        TID, user_id=UID))
    assert captured["user_id"] == UID
    assert captured["tender_id"] == TID
    assert "$or" not in captured


def test_service_passes_user_id(monkeypatch):
    called: dict = {}

    async def fake(tender_id, user_id=None):
        called["tender_id"] = tender_id
        called["user_id"] = user_id
        return []

    monkeypatch.setattr(service.agent_report_repo,
                        "list_reports_for_tender", fake)
    asyncio.run(service.list_tender_reports(TID, user_id=UID))
    assert called == {"tender_id": TID, "user_id": UID}
