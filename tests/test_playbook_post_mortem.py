"""Tests για Post-mortem (pure helpers + orchestration με fake DB)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from bson import ObjectId

from backend.core.investsense import playbook

TID = ObjectId()
MID = ObjectId()


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    def sort(self, *args, **kwargs):
        return self

    async def to_list(self, limit=None):
        return self.rows[:limit] if limit else self.rows


class _Coll:
    def __init__(self, docs):
        self.docs = docs

    async def find_one(self, query=None, *args, **kwargs):
        return self.docs[0] if self.docs else None

    def find(self, *args, **kwargs):
        return _Cursor(self.docs)


class FakeDB:
    def __init__(self, tender, match=None, outcomes=None, events=None):
        self.data = {
            "tenders": [tender] if tender else [],
            "matches": [match] if match else [],
            "bid_outcomes": outcomes or [],
            "match_feedback_events": events or [],
        }

    def __getitem__(self, name):
        return _Coll(self.data.get(name, []))


def _run(tender, match=None, outcomes=None, events=None, agg=None):
    async def fake_agg(db, user_id, *, cpv6, authority):
        return agg or {
            "cpv": {"n": 0, "lessons": []},
            "authority": {"n": 0, "lessons": []},
        }

    original = playbook._aggregate_outcomes
    playbook._aggregate_outcomes = fake_agg
    try:
        return asyncio.run(playbook.build_post_mortem(
            FakeDB(tender, match, outcomes, events), str(TID), "u1"))
    finally:
        playbook._aggregate_outcomes = original


def _tender():
    return {
        "_id": TID,
        "title": "Δοκιμαστικός",
        "authority_name": "ΥΠΟΥΡΓΕΙΟ ΔΟΚΙΜΗΣ",
        "cpv_codes": ["30197643-5"],
    }


def _match(status="lost", decision="compatible", confidence=0.82):
    return {
        "_id": MID,
        "tender_id": TID,
        "user_status": status,
        "ai_gate_decision": decision,
        "ai_gate_confidence": confidence,
    }


def _outcome(won=False, our=110.0, winner=100.0):
    return {
        "user_id": "u1",
        "tender_id": TID,
        "match_id": MID,
        "won": won,
        "our_price": our,
        "winner_price": winner,
        "cpv6": "301976",
        "authority_name": "ΥΠΟΥΡΓΕΙΟ ΔΟΚΙΜΗΣ",
    }


def test_price_analysis_lost_expensive():
    p = playbook._price_analysis(False, 110, 100)
    assert p["gap_eur"] == 10.0
    assert p["gap_pct"] == 10.0
    assert "ακριβότερη" in p["note"]


def test_price_analysis_lost_cheaper():
    p = playbook._price_analysis(False, 90, 100)
    assert p["gap_pct"] == -10.0
    assert "φθηνότεροι" in p["note"]


def test_gate_verdict_false_positive():
    g = playbook._gate_verdict("compatible", 0.8, False)
    assert g["correct"] is False
    assert "false positive" in g["label"]


def test_gate_verdict_false_negative():
    g = playbook._gate_verdict("incompatible", 0.9, True)
    assert g["correct"] is False
    assert "false negative" in g["label"]


def test_gate_verdict_correct():
    assert playbook._gate_verdict("incompatible", 0.9, False)["correct"] is True
    assert playbook._gate_verdict("compatible", 0.9, True)["correct"] is True


def test_thumbs_summary_lost_with_up():
    events = [
        {"prev_status": "new", "new_status": "interested"},
        {"prev_status": "interested", "new_status": "lost"},
    ]
    t = playbook._thumbs_summary(events, "lost")
    assert t["interested"] == 1
    assert "δεν επιβεβαιώθηκε" in t["verdict"]


def test_post_mortem_lost():
    agg = {
        "cpv": {"n": 5, "wins": 1, "median_loss_gap_pct": 12.0,
                "gate_n": 4, "gate_accuracy": 0.5,
                "lessons": ["CPV 301976: 1/5 νίκες (20%)."]},
        "authority": {"n": 2, "lessons": ["Φορέας: n=2 — μικρό δείγμα."]},
    }
    events = [
        {"prev_status": "new", "new_status": "interested"},
        {"prev_status": "interested", "new_status": "lost"},
    ]
    out = _run(_tender(), match=_match(), outcomes=[_outcome()],
               events=events, agg=agg)
    assert out["available"] is True
    assert out["outcome"]["won"] is False
    assert out["outcome"]["gap_pct"] == 10.0
    assert out["ai_gate"]["correct"] is False
    assert out["thumbs"]["interested"] == 1
    joined = " ".join(out["lessons"])
    assert "ακριβότερος" in joined
    assert "false positive" in joined
    assert "1/5 νίκες" in joined
    assert out["aggregates"]["cpv"]["n"] == 5


def test_post_mortem_unavailable_without_outcome():
    out = _run(_tender(), match=_match(status="submitted"), outcomes=[])
    assert out["available"] is False
    assert "Αποτέλεσμα" in out["next_step"]


def test_post_mortem_unavailable_without_match():
    out = _run(_tender(), match=None, outcomes=[])
    assert out["available"] is False
