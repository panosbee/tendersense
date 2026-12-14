"""Tests — Deadline Engine (D-7/D-3/D-1): pure helpers + sweep (fake DB)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.core.notifications import service as svc
from backend.core.notifications.service import (
    _best_sent_rank,
    _milestone_copy,
    _target_milestone,
)

# ── pure: _target_milestone ──────────────────────────────────────────────


@pytest.mark.parametrize("hours,expected", [
    (None, None),
    (200.0, None), (169.0, None),
    (168.0, "D7"), (100.0, "D7"), (72.5, "D7"),
    (72.0, "D3"), (50.0, "D3"), (24.5, "D3"),
    (24.0, "D1"), (12.0, "D1"), (0.5, "D1"),
])
def test_target_milestone(hours, expected):
    assert _target_milestone(hours) == expected


@pytest.mark.parametrize("sent,expected", [
    ([], 0), ([None], 3), (["D7"], 1), (["D7", "D3"], 2),
    (["D1"], 4), (["D2", "D1"], 4), (["D3", "D7"], 2),
])
def test_best_sent_rank(sent, expected):
    assert _best_sent_rank(sent) == expected


def test_rank_order_escalation_rules():
    # D1 (4) πάνω από legacy D2 (3) → στέλνεται· D3 (2) κάτω από D2 → όχι.
    assert svc._MILESTONE_RANK["D1"] > _best_sent_rank([None])
    assert svc._MILESTONE_RANK["D3"] <= _best_sent_rank([None])
    assert svc._MILESTONE_RANK["D3"] > _best_sent_rank(["D7"])
    assert svc._MILESTONE_RANK["D1"] > _best_sent_rank(["D3"])


def test_milestone_copy_d1_today():
    lead, headline = _milestone_copy("D1", 8)
    assert lead == "σήμερα"
    assert "ΣΗΜΕΡΑ" in headline


def test_milestone_copy_d1_tomorrow():
    lead, headline = _milestone_copy("D1", 20)
    assert lead == "αύριο"
    assert "ΑΥΡΙΟ" in headline


def test_milestone_copy_d3_days():
    lead, _ = _milestone_copy("D3", 50)
    assert lead == "σε 3 ημέρες"
    lead2, _ = _milestone_copy("D3", 25)
    assert lead2 == "σε 2 ημέρες"


def test_milestone_copy_d7_days():
    lead, _ = _milestone_copy("D7", 100)
    assert lead == "σε 5 ημέρες"
    lead2, _ = _milestone_copy("D7", 167)
    assert lead2 == "σε 7 ημέρες"


# ── sweep (fake DB) ──────────────────────────────────────────────────────


class _Cur:
    def __init__(self, docs):
        self._docs = list(docs)
        self._it = iter(self._docs)

    def __aiter__(self):
        self._it = iter(self._docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration

    async def to_list(self, length=None):
        return list(self._docs)


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.upserts = []

    def find(self, query, projection=None, **kw):
        return _Cur(self.docs)

    async def find_one(self, query, projection=None, **kw):
        for d in self.docs:
            if all(d.get(k) == v for k, v in query.items()):
                return dict(d)
        return None

    async def update_one(self, query, update, upsert=False, **kw):
        self.upserts.append((query, update))
        return SimpleNamespace(upserted_id="x", modified_count=1)


class _Db(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


def _match_doc(hours_from_now: float, m: dict | None = None, **over):
    doc = {
        "_id": "m1", "user_id": "u1", "user_status": "interested",
        "tender_deadline": datetime.now(timezone.utc) + timedelta(hours=hours_from_now),
        "tender_title": "Δοκιμαστικός Διαγωνισμός",
        "tender_authority_name": "Δήμος Δοκιμής",
        "product_name": "Switch 48p", "score": 0.9, "tender_id": "t1",
    }
    if m:
        doc.update(m)
    doc.update(over)
    return doc


def _setup(monkeypatch, matches, reminders=None, drafts=None, tg_sent=None,
           email_sent=None):
    async def fake_tg(token, chat, text):
        if tg_sent is not None:
            tg_sent.append(text)
        return True

    async def fake_email(addr, subject, body, body_text):
        if email_sent is not None:
            email_sent.append(subject)
        return True

    monkeypatch.setattr(svc, "_send_telegram", fake_tg)
    monkeypatch.setattr(svc, "_send_email", fake_email)
    monkeypatch.setattr(svc, "_in_quiet_hours", lambda a, b: False)
    monkeypatch.setattr(svc, "get_settings", lambda: SimpleNamespace(
        deadline_reminder_hours=168,
        notifications_app_base_url="https://app.example.com",
        telegram_bot_token="tok",
    ))
    reminders = reminders or _Col()
    db = _Db({
        "matches": _Col(matches),
        "deadline_reminders": reminders,
        "users": _Col([{
            "_id": "u1", "active": True,
            "notification_prefs": {
                "enabled": True, "telegram_enabled": True,
                "telegram_chat_id": "c1",
            },
        }]),
        "drafts": drafts or _Col(),
    })
    monkeypatch.setattr(svc, "get_db", lambda: db)
    return reminders


@pytest.mark.asyncio
async def test_sweep_sends_d3_and_records_milestone(monkeypatch):
    sent: list[str] = []
    reminders = _setup(monkeypatch, [_match_doc(50), _match_doc(200, m={"_id": "m2"})],
                       tg_sent=sent)
    stats = await svc.sweep_deadline_reminders()
    assert stats["checked"] == 2          # το 200h σαρώθηκε…
    assert stats["telegram_sent"] == 1    # …αλλά ΔΕΝ ειδοποιήθηκε (εκτός ορίζοντα)
    assert stats["milestones"] == {"D3": 1}
    assert reminders.upserts
    q, upd = reminders.upserts[0]
    assert q["milestone"] == "D3"
    assert upd["$set"]["hours_before"] == pytest.approx(50, abs=1)
    assert "σε 3 ημέρες" in sent[0]
    assert "Inbox" in sent[0]


@pytest.mark.asyncio
async def test_sweep_skips_same_milestone(monkeypatch):
    sent: list[str] = []
    reminders = _Col([{"user_id": "u1", "match_id": "m1", "milestone": "D3"}])
    _setup(monkeypatch, [_match_doc(50)], reminders=reminders, tg_sent=sent)
    stats = await svc.sweep_deadline_reminders()
    assert stats["checked"] == 1
    assert stats["telegram_sent"] == 0
    assert reminders.upserts == []


@pytest.mark.asyncio
async def test_sweep_escalates_d7_to_d3(monkeypatch):
    reminders = _Col([{"user_id": "u1", "match_id": "m1", "milestone": "D7"}])
    _setup(monkeypatch, [_match_doc(50)], reminders=reminders)
    stats = await svc.sweep_deadline_reminders()
    assert stats["milestones"] == {"D3": 1}


@pytest.mark.asyncio
async def test_sweep_d1_without_draft_points_to_proposal(monkeypatch):
    sent: list[str] = []
    _setup(monkeypatch, [_match_doc(10)], tg_sent=sent)
    stats = await svc.sweep_deadline_reminders()
    assert stats["milestones"] == {"D1": 1}
    assert "Ξεκίνα το προσχέδιο" in sent[0]
    assert "/proposal/t1" in sent[0]


@pytest.mark.asyncio
async def test_sweep_d1_with_draft_points_to_drafts(monkeypatch):
    sent: list[str] = []
    drafts = _Col([{"match_id": "m1", "_id": "d1"}])
    _setup(monkeypatch, [_match_doc(10)], drafts=drafts, tg_sent=sent)
    stats = await svc.sweep_deadline_reminders()
    assert stats["milestones"] == {"D1": 1}
    assert "προσχέδιό σου είναι έτοιμο" in sent[0]
    assert "/drafts" in sent[0]


@pytest.mark.asyncio
async def test_sweep_legacy_d2_blocks_d3_not_d1(monkeypatch):
    reminders = _Col([{"user_id": "u1", "match_id": "m1"}])  # legacy — χωρίς milestone
    _setup(monkeypatch, [_match_doc(50)], reminders=reminders)
    stats = await svc.sweep_deadline_reminders()
    assert stats["telegram_sent"] == 0  # D3 ≤ D2 → skip

    monkeypatch.undo()
    reminders2 = _Col([{"user_id": "u1", "match_id": "m1"}])
    _setup(monkeypatch, [_match_doc(10)], reminders=reminders2)
    stats2 = await svc.sweep_deadline_reminders()
    assert stats2["milestones"] == {"D1": 1}  # D1 > D2 → στέλνεται
