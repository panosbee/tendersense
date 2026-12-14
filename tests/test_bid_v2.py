"""Tests: 📋 Bid Room v2 — templates, autofill parsing, versions."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.core.agent import bid_templates as bt
from backend.core.agent.bid_room import (
    DEFAULT_WORKBACK,
    _norm_status,
    _rows_from_payload,
)

NOW = datetime(2026, 10, 18, tzinfo=timezone.utc)


def test_pick_template_for_cpv():
    assert bt.pick_template_for_cpv(["72000000"]) == "it_cloud"
    assert bt.pick_template_for_cpv(["33100000"]) == "medical"
    assert bt.pick_template_for_cpv(["45000000"]) == "construction"
    assert bt.pick_template_for_cpv(["99999999"]) == "generic"
    assert bt.pick_template_for_cpv([]) == "generic"


def test_template_checklist_and_sections():
    t = bt.BUILTIN["it_cloud"]
    cl = bt.template_checklist(t)
    assert len(cl) == len(t["checklist"])
    assert cl[0]["status"] == "needs_review"
    secs = bt.template_sections(t)
    assert secs[0]["title"] == t["sections"][0]
    assert secs[0]["status"] == "draft"


def test_template_workback_offsets():
    t = {"workback": [("Task A", -2, "owner"), ("Task B", 0, "reviewer")]}
    tasks = bt.template_workback(t, NOW, DEFAULT_WORKBACK)
    assert len(tasks) == 2
    assert tasks[0]["title"] == "Task A"
    assert tasks[0]["due_at"] == NOW.replace(day=16)
    assert tasks[1]["depends_on"] == ["t1"]


def test_template_workback_fallback_default():
    t = {"workback": []}
    tasks = bt.template_workback(t, NOW, DEFAULT_WORKBACK)
    assert len(tasks) == len(DEFAULT_WORKBACK)


def test_norm_status():
    assert _norm_status("Covered") == "covered"
    assert _norm_status("ok") == "covered"
    assert _norm_status("missing") == "missing"
    assert _norm_status("partial") == "needs_review"
    assert _norm_status(None) == "needs_review"


def test_rows_from_payload_nested_and_json():
    payload = {"content": {"rows": [
        {"requirement": "ISO 27001", "status": "covered"},
        {"name": "Εγγύηση", "status": "missing"},
    ]}}
    rows = _rows_from_payload(payload)
    assert len(rows) == 2
    assert rows[0]["requirement"] == "ISO 27001"
    assert rows[1]["status"] == "missing"
    # string JSON
    rows2 = _rows_from_payload(
        '{"requirements": [{"title": "GDPR", "status": "ok"}]}')
    assert rows2 and rows2[0]["requirement"] == "GDPR"
    # άκυρο
    assert _rows_from_payload("not json") == []
    assert _rows_from_payload([]) == []
