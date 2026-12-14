"""Tests — Δελτίο v2 (insights_digest): pure actions + sweep (fake DB)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.core.agents import insights_digest as idg
from backend.core.agents.insights_digest import (
    _build_actions,
    _deadline_when,
    _render_actions_email_html,
    _render_actions_text,
    _render_actions_tg,
)

# ── pure: _deadline_when ─────────────────────────────────────────────────


@pytest.mark.parametrize("hours,expected", [
    (1.0, "σε λίγες ώρες"),
    (6.0, "σε λίγες ώρες"),
    (6.5, "σήμερα"),
    (24.0, "σήμερα"),
    (25.0, "σε 2 ημέρες"),
    (48.0, "σε 2 ημέρες"),
    (72.0, "σε 3 ημέρες"),
    (73.0, "σε 4 ημέρες"),
    (168.0, "σε 7 ημέρες"),
])
def test_deadline_when(hours, expected):
    assert _deadline_when(hours) == expected


# ── pure: _build_actions ─────────────────────────────────────────────────


def _dl(hours, tid="t1", title="Διαγωνισμός Α", has_draft=False):
    return {"tender_id": tid, "title": title,
            "hours_left": hours, "has_draft": has_draft}


def test_build_actions_empty():
    assert _build_actions(deadlines=[], new_matches=[],
                          watch_unread=0, watch_titles=[]) == []


def test_build_actions_d1_no_draft_goes_to_proposal():
    acts = _build_actions(deadlines=[_dl(10)], new_matches=[],
                          watch_unread=0, watch_titles=[])
    assert len(acts) == 1
    a = acts[0]
    assert a["kind"] == "deadline_d1" and a["icon"] == "🚨"
    assert a["title"] == "Λήγει σήμερα — ξεκίνα το προσχέδιο"
    assert a["subtitle"] == "Διαγωνισμός Α"
    assert a["url"] == "/proposal/t1"


def test_build_actions_d1_with_draft_goes_to_drafts():
    acts = _build_actions(deadlines=[_dl(10, has_draft=True)], new_matches=[],
                          watch_unread=0, watch_titles=[])
    a = acts[0]
    assert a["title"] == "Λήγει σήμερα — ολοκλήρωσε & υπέβαλε"
    assert a["url"] == "/drafts"
    assert a["priority"] == 100


def test_build_actions_d3_and_d7_wording():
    acts = _build_actions(
        deadlines=[_dl(50, tid="t3"), _dl(100, tid="t7", title="Διαγωνισμός Β")],
        new_matches=[], watch_unread=0, watch_titles=[])
    assert acts[0]["title"] == "Λήγει σε 3 ημέρες — πάρε απόφαση"
    assert acts[0]["url"] == "/tenders/t3"
    assert acts[1]["title"] == "Λήγει σε 5 ημέρες — δες το"
    assert acts[1]["url"] == "/tenders/t7"


def test_build_actions_cap_three_and_priority_order():
    acts = _build_actions(
        deadlines=[_dl(10, tid="t1"), _dl(50, tid="t3"), _dl(100, tid="t7")],
        new_matches=[{"tender_title": "Νέο", "tender_authority_name": "Δήμος",
                      "score": 0.9}],
        watch_unread=2, watch_titles=["A", "B"])
    assert len(acts) == 3
    assert [a["kind"] for a in acts] == ["deadline_d1", "deadline_d3", "deadline_d7"]


def test_build_actions_watch_and_new_match():
    acts = _build_actions(
        deadlines=[],
        new_matches=[{"tender_title": "Switch 48p", "tender_authority_name": "Δήμος Λ",
                      "score": 0.87},
                     {"tender_title": "Router", "tender_authority_name": "Δήμος Κ",
                      "score": 0.7}],
        watch_unread=1, watch_titles=["Νέο έγγραφο"])
    assert acts[0]["kind"] == "watch"
    assert acts[0]["title"] == "1 νέο στις κινήσεις των Ακολουθώ σου"
    assert acts[0]["subtitle"] == "Νέο έγγραφο"
    assert acts[0]["url"] == "/watchlist"
    assert acts[1]["kind"] == "new_match"
    assert acts[1]["title"] == "Νέο match: Switch 48p"
    assert "Δήμος Λ" in acts[1]["subtitle"]
    assert "match 87%" in acts[1]["subtitle"]
    assert "+1 ακόμη" in acts[1]["subtitle"]


# ── pure: renderers ──────────────────────────────────────────────────────


def test_render_tg_empty_is_clean_day():
    assert _render_actions_tg([], "https://app.example") == (
        "🎯 <b>Σήμερα:</b> καθαρή μέρα — μηδέν εκκρεμότητες ✅")


def test_render_tg_numbers_and_escapes():
    acts = [{"icon": "🚨", "title": "Λήγει <b>τώρα</b>", "subtitle": "A & B",
             "url": "/proposal/t1", "kind": "deadline_d1", "priority": 98}]
    out = _render_actions_tg(acts, "https://app.example")
    assert "1. 🚨 <b>Λήγει &lt;b&gt;τώρα&lt;/b&gt;</b>" in out
    assert "A &amp; B" in out
    assert 'href="https://app.example/proposal/t1"' in out


def test_render_text_has_urls_no_html():
    acts = [{"icon": "👁", "title": "2 νέα", "subtitle": None,
             "url": "/watchlist", "kind": "watch", "priority": 65}]
    out = _render_actions_text(acts, "https://app.example")
    assert "1. 2 νέα" in out
    assert "https://app.example/watchlist" in out
    assert "<b>" not in out


def test_render_email_html_has_list_and_link():
    acts = [{"icon": "⏰", "title": "Λήγει σε 3 ημέρες — πάρε απόφαση",
             "subtitle": "X", "url": "/tenders/t3", "kind": "deadline_d3",
             "priority": 85}]
    out = _render_actions_email_html(acts, "https://app.example")
    assert "<ol" in out and "href='https://app.example/tenders/t3'" in out
    assert _render_actions_email_html([], "https://app.example").startswith("<p")


# ── sweep (fake DB) ──────────────────────────────────────────────────────


class _Cur:
    def __init__(self, docs):
        self._docs = list(docs)

    def __aiter__(self):
        self._it = iter(self._docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration

    def sort(self, *a, **kw):
        return self

    def limit(self, *a, **kw):
        return self

    async def to_list(self, length=None):
        return list(self._docs)


def _get_path(doc, dotted):
    cur = doc
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _match_q(doc, query):
    for k, v in query.items():
        dv = _get_path(doc, k)
        if k == "user_id" and isinstance(v, str):
            if str(dv) != v:
                return False
        elif isinstance(v, dict):
            if "$in" in v and dv not in v["$in"]:
                return False
        elif dv != v:
            return False
    return True


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.upserts = []

    def find(self, query=None, projection=None, **kw):
        docs = [d for d in self.docs if _match_q(d, query or {})]
        return _Cur(docs)

    async def find_one(self, query, projection=None, **kw):
        for d in self.docs:
            if _match_q(d, query):
                return dict(d)
        return None

    async def count_documents(self, query, **kw):
        return len([d for d in self.docs if _match_q(d, query)])

    async def update_one(self, query, update, upsert=False, **kw):
        self.upserts.append((query, update))
        return SimpleNamespace(upserted_id="x", modified_count=1)


class _MatchesCol(_Col):
    """Ξεχωρίζει τα 3 ερωτήματα του sweep (new / outcomes / interested)."""

    def __init__(self, deadlines=None, new_matches=None, outcomes=None):
        super().__init__()
        self.deadlines = list(deadlines or [])
        self.new_matches = list(new_matches or [])
        self.outcomes = list(outcomes or [])

    def find(self, query=None, projection=None, **kw):
        q = query or {}
        if "matched_at" in q:
            return _Cur(self.new_matches)
        ustat = q.get("user_status")
        if ustat == "interested":
            return _Cur(self.deadlines)
        if isinstance(ustat, dict):
            return _Cur(self.outcomes)
        return _Cur([])


class _Db(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


class _LLM:
    def __init__(self, content="Πλαίσιο ημέρας.", calls=None):
        self._calls = calls if calls is not None else []

        async def create(**kw):
            self._calls.append(kw)
            return SimpleNamespace(
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10),
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


def _setup(monkeypatch, *, matches=None, watches=None, drafts=None,
           digests=None, tg_sent=None, llm_calls=None):
    async def fake_tg(token, chat, text):
        if tg_sent is not None:
            tg_sent.append(text)
        return True

    async def fake_email(addr, subject, body, body_text):
        return True

    monkeypatch.setattr(idg, "_send_telegram", fake_tg)
    monkeypatch.setattr(idg, "_send_email", fake_email)
    monkeypatch.setattr(idg, "estimate_cost_eur", lambda *a, **k: 0.001)
    monkeypatch.setattr(idg, "get_settings", lambda: SimpleNamespace(
        telegram_bot_token="tok",
        notifications_app_base_url="https://app.example",
        llm_model_chat="fake-model",
    ))
    monkeypatch.setattr(idg, "get_llm_client",
                        lambda: _LLM(calls=llm_calls or []))
    digests = digests if digests is not None else _Col()
    db = _Db({
        "users": _Col([{
            "_id": "u1", "email": "u1@example.com", "active": True,
            "license_status": "active",
            "notification_prefs": {
                "enabled": True, "telegram_enabled": True,
                "telegram_chat_id": "c1",
            },
        }]),
        "matches": matches or _MatchesCol(),
        "drafts": drafts or _Col(),
        "agent_reports": _Col(),
        "watchlist_feed": _Col(watches),
        "insights_digests": digests,
    })
    monkeypatch.setattr(idg, "get_db", lambda: db)
    return digests


def _deadline_doc(hours, tid="t9", title="Διαγωνισμός Ω"):
    return {
        "_id": "m9", "user_id": "u1",
        "tender_id": tid, "tender_title": title,
        "tender_deadline": datetime.now(UTC) + timedelta(hours=hours),
    }


@pytest.mark.asyncio
async def test_sweep_watch_only_user_gets_digest(monkeypatch):
    sent: list[str] = []
    digests = _setup(
        monkeypatch,
        watches=[
            {"user_id": "u1", "title": "Νέο tender A", "read": False},
            {"user_id": "u1", "title": "Νέο tender B", "read": False},
            {"user_id": "u1", "title": "Παλιό", "read": True},
        ],
        tg_sent=sent)
    stats = await idg.sweep_insights_digests()
    assert stats["delivered"] == 1
    assert stats["with_actions"] == 1
    assert stats["skipped"] == 0
    text = sent[0]
    assert "🎯 <b>Σήμερα:</b>" in text
    assert "2 νέα στις κινήσεις των Ακολουθώ σου" in text
    assert "/watchlist" in text
    assert "καθαρή μέρα" not in text
    q, upd = digests.upserts[0]
    assert q == {"user_id": "u1", "day": idg._day_key(datetime.now(UTC))}
    assert upd["$set"]["watch_unread"] == 2
    assert upd["$set"]["actions"][0]["kind"] == "watch"


@pytest.mark.asyncio
async def test_sweep_quiet_user_is_skipped(monkeypatch):
    calls: list = []
    _setup(monkeypatch, llm_calls=calls)
    stats = await idg.sweep_insights_digests()
    assert stats["delivered"] == 0
    assert stats["skipped"] == 1
    assert calls == []  # ούτε ένα LLM call


@pytest.mark.asyncio
async def test_sweep_d1_with_draft_renders_submit_cta(monkeypatch):
    sent: list[str] = []
    _setup(
        monkeypatch,
        matches=_MatchesCol(deadlines=[_deadline_doc(10)]),
        drafts=_Col([{"match_id": "m9", "user_id": "u1"}]),
        tg_sent=sent)
    stats = await idg.sweep_insights_digests()
    assert stats["delivered"] == 1
    assert stats["with_actions"] == 1
    assert "ολοκλήρωσε &amp; υπέβαλε" in sent[0]
    assert "/drafts" in sent[0]


@pytest.mark.asyncio
async def test_sweep_skips_when_today_already_delivered(monkeypatch):
    digests = _setup(monkeypatch)
    today = idg._day_key(datetime.now(UTC))
    digests.docs.append({"user_id": "u1", "day": today, "digest": "x"})
    stats = await idg.sweep_insights_digests()
    assert stats["delivered"] == 0
    assert stats["skipped"] == 1
