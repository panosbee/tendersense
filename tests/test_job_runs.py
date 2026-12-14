"""Durable job run ledger helpers."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from backend.core.jobs import runs


def test_run_id_is_stable_for_job_schedule():
    ev = SimpleNamespace(job_id="pending_drain",
                         scheduled_run_time=datetime(2026, 10, 24, 10, 0,
                                                     tzinfo=timezone.utc))
    assert runs._run_id(ev) == runs._run_id(ev)
    assert runs._run_id(ev).startswith("pending_drain:")


def test_install_is_idempotent(monkeypatch):
    class Sch:
        def __init__(self):
            self.calls = 0

        def add_listener(self, fn, mask):
            self.calls += 1

    s = Sch()
    monkeypatch.setattr(runs, "_dispatch", lambda ev: None)
    runs.install(s)
    runs.install(s)
    assert s.calls == 1
