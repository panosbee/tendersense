"""Tests — Alerts engine (Γ7) — pure builders."""
from backend.api.authority import (
    _build_contract_modified_alerts,
    _build_expiry_alerts,
    _build_ledger_alerts,
    _build_stalled_chain_alerts,
)


def test_stalled_chain_alert():
    projects = [{"key": "p:1", "canonical_title": "Έργο X",
                 "stage_history": [{"stage": "included"}]}]
    alerts = _build_stalled_chain_alerts(projects, set(), set())
    assert len(alerts) == 1
    assert alerts[0]["kind"] == "stalled_chain"
    # tendered → κανένα alert
    projects2 = [{"key": "p:2", "stage_history": [{"stage": "tendered"}]}]
    assert _build_stalled_chain_alerts(projects2, set(), set()) == []


def test_stalled_chain_confirmed_skipped():
    projects = [{"key": "p:1", "stage_history": [{"stage": "included"}]}]
    assert _build_stalled_chain_alerts(projects, {"p:1"}, set()) == []
    assert _build_stalled_chain_alerts(projects, set(), {"p:1"}) == []


def test_expiry_alert_only_within_90_days():
    expiring = [
        {"title": "Σύμβαση Α", "adam": "A1", "days_until_expiry": 30},
        {"title": "Σύμβαση Β", "adam": "A2", "days_until_expiry": 120},
        {"title": "Σύμβαση Γ", "adam": "A3", "days_until_expiry": None},
    ]
    alerts = _build_expiry_alerts(expiring)
    assert len(alerts) == 1
    assert alerts[0]["adam"] == "A1"


def test_contract_modified_alert():
    projects = [{
        "key": "p:1", "canonical_title": "Έργο",
        "contracts": [
            {"adam": "ADAM1", "refs": {"next_modified": "ADAM2"}},
            {"adam": "ADAM3", "refs": {}},
        ],
    }]
    alerts = _build_contract_modified_alerts(projects)
    assert len(alerts) == 1
    assert alerts[0]["kind"] == "contract_modified"
    assert alerts[0]["adam"] == "ADAM1"


def test_budget_changed_alert_detects_two_values():
    events = [
        {"event_type": "contract_signed", "entity": "c:1",
         "payload": {"value_eur": 1000}},
        {"event_type": "contract_signed", "entity": "c:1",
         "payload": {"value_eur": 1500}},
        {"event_type": "contract_signed", "entity": "c:2",
         "payload": {"value_eur": 2000}},
    ]
    alerts = _build_ledger_alerts(events, {})
    assert len(alerts) == 1
    assert alerts[0]["kind"] == "budget_changed"
    assert "1 συμβάσεις" in alerts[0]["project"]


def test_new_evidence_alert():
    alerts = _build_ledger_alerts(
        [], {"stage_transition": 12, "payment": 5, "other": 3})
    assert len(alerts) == 1
    assert alerts[0]["kind"] == "new_evidence"
    assert "12" in alerts[0]["project"]


def test_no_alerts_when_quiet():
    assert _build_ledger_alerts([], {"payment": 2}) == []
    assert _build_ledger_alerts([], {}) == []
