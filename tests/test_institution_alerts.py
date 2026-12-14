"""Tests: institutional alerts (pure)."""
from datetime import datetime, timedelta, timezone

from backend.core.fundsense.institution_alerts import build_alerts

NOW = datetime(2026, 10, 19, tzinfo=timezone.utc)


def _call(sid="s1", title="Ψηφιακό έργο cloud", status="open",
          first_seen=None, deadline=None, revision=0, last_seen=None):
    return {"source_id": sid, "title": title, "summary": "",
            "program": "ΕΣΠΑ", "call_status": status,
            "first_seen": first_seen or (NOW - timedelta(days=2)),
            "last_seen": last_seen, "deadline": deadline,
            "revision": revision}


def test_new_matching_call():
    out = build_alerts([_call()], ["cloud"], now=NOW)
    assert len(out) == 1
    assert out[0]["kind"] == "new_call"
    assert out[0]["matched_keywords"] == ["cloud"]


def test_no_keywords_no_alerts():
    assert build_alerts([_call()], [], now=NOW) == []


def test_old_call_not_new():
    old = _call(first_seen=NOW - timedelta(days=40))
    assert build_alerts([old], ["cloud"], now=NOW) == []


def test_closed_call_not_new():
    assert build_alerts([_call(status="closed")], ["cloud"], now=NOW) == []


def test_deadline_soon_for_saved():
    dl = NOW + timedelta(days=5)
    out = build_alerts([_call(deadline=dl)], ["cloud"],
                       {"s1": "saved"}, now=NOW)
    kinds = {a["kind"] for a in out}
    assert "deadline_soon" in kinds
    d = next(a for a in out if a["kind"] == "deadline_soon")
    assert d["days_left"] == 5 and d["severity"] == "warning"


def test_deadline_far_not_alerted():
    dl = NOW + timedelta(days=60)
    out = build_alerts([_call(deadline=dl)], ["cloud"], {"s1": "applied"},
                       now=NOW)
    assert all(a["kind"] != "deadline_soon" for a in out)


def test_deadline_no_state_not_alerted():
    dl = NOW + timedelta(days=3)
    out = build_alerts([_call(deadline=dl)], ["cloud"], {}, now=NOW)
    assert all(a["kind"] != "deadline_soon" for a in out)


def test_revision_alert_dedup_key():
    out = build_alerts([_call(revision=2, last_seen=NOW)], ["cloud"],
                       now=NOW)
    upd = [a for a in out if a["kind"] == "call_updated"]
    assert upd and upd[0]["key"] == "call_updated:s1:2"


def test_dedup_same_call():
    call = _call()
    out = build_alerts([call, call], ["cloud"], now=NOW)
    assert len(out) == 1


def test_warning_before_info():
    dl = NOW + timedelta(days=2)
    out = build_alerts([_call(deadline=dl), _call(sid="s2")], ["cloud"],
                       {"s1": "saved"}, now=NOW)
    assert out[0]["severity"] == "warning"
