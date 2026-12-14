"""Tests — State machines (Φάση Α, Ε3) — pure + integration με ledger (fake)."""
from datetime import datetime, timezone

import pytest

import backend.core.agent.event_ledger as ledger
from backend.core.agent.state_machines import (
    CONTRACT,
    OPPORTUNITY,
    PROJECT,
    SUBMISSION,
    StateMachine,
    TransitionError,
    record_transition,
)


class FakeEvents:
    def __init__(self):
        self.docs: list[dict] = []

    async def find_one(self, q=None, projection=None, sort=None, **kw):
        for d in self.docs:
            if all(d.get(k) == v for k, v in (q or {}).items()):
                return d
        return None

    async def insert_one(self, doc):
        self.docs.append(dict(doc))
        return type("R", (), {"inserted_id": "fake"})


class FakeDB:
    def __init__(self):
        self.events = FakeEvents()

    def __getitem__(self, name):
        return self.events


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(ledger, "get_db", lambda: fake)
    return fake


# ── Pure μηχανές ─────────────────────────────────────────────────────────────

def test_project_valid_linear_path():
    path = ["funding", "included", "tendered", "contracted", "paid"]
    prev = None
    for stage in path:
        t = PROJECT.validate(prev, stage, approved_by="human")
        assert t.to_stage == stage
        prev = stage


def test_project_paid_without_contracted_rejected():
    with pytest.raises(TransitionError):
        PROJECT.validate("tendered", "paid")


def test_project_paid_requires_approval():
    with pytest.raises(TransitionError):
        PROJECT.validate("contracted", "paid")  # χωρίς approved_by
    t = PROJECT.validate("contracted", "paid", approved_by="admin")
    assert t.to_stage == "paid"


def test_project_reject_by_authority_allowed():
    t = PROJECT.validate("included", "rejected_by_authority", approved_by="user")
    assert t.to_stage == "rejected_by_authority"


def test_opportunity_win_lose_gates():
    with pytest.raises(TransitionError):
        OPPORTUNITY.validate("bid", "won")  # θέλει έγκριση
    assert OPPORTUNITY.validate("bid", "won", approved_by="pm").to_stage == "won"
    assert OPPORTUNITY.validate("bid", "lost", approved_by="pm").to_stage == "lost"
    with pytest.raises(TransitionError):
        OPPORTUNITY.validate("new", "bid")  # πηδάει το qualified


def test_contract_expiry_cycle():
    assert CONTRACT.validate("active", "modified").to_stage == "modified"
    assert CONTRACT.validate("modified", "active").to_stage == "active"
    assert CONTRACT.validate("active", "expiring").to_stage == "expiring"
    with pytest.raises(TransitionError):
        CONTRACT.validate("expiring", "renewed")  # θέλει έγκριση
    assert CONTRACT.validate("expiring", "renewed", approved_by="owner").to_stage == "renewed"


def test_submission_frozen_at_submit():
    assert SUBMISSION.validate("approved", "submitted", approved_by="owner").to_stage == "submitted"
    with pytest.raises(TransitionError):
        SUBMISSION.validate("submitted", "edited")  # frozen snapshot


# ── Integration με ledger ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_record_transition_writes_event(fake_db):
    res = await record_transition(
        machine=PROJECT, entity="p:t1", from_stage="included",
        to_stage="tendered", approved_by="user", refs=["ADA1"])
    assert res.error is None
    assert res.event_fingerprint is not None
    assert fake_db.events.docs[0]["event_type"] == "stage_transition"
    assert fake_db.events.docs[0]["payload"]["stage"] == "tendered"


@pytest.mark.asyncio
async def test_record_transition_invalid_writes_nothing(fake_db):
    res = await record_transition(
        machine=PROJECT, entity="p:t2", from_stage="tendered",
        to_stage="paid")  # άκυρη (χωρίς contracted) — και χωρίς έγκριση
    assert res.error is not None
    assert fake_db.events.docs == []


@pytest.mark.asyncio
async def test_record_transition_requires_approval(fake_db):
    res = await record_transition(
        machine=CONTRACT, entity="c:1", from_stage="expiring",
        to_stage="renewed")  # χωρίς approved_by
    assert res.error is not None
    assert "έγκριση" in res.error
    assert fake_db.events.docs == []


@pytest.mark.asyncio
async def test_record_transition_approved_ok(fake_db):
    res = await record_transition(
        machine=CONTRACT, entity="c:1", from_stage="expiring",
        to_stage="renewed", approved_by="owner")
    assert res.error is None
    assert len(fake_db.events.docs) == 1
