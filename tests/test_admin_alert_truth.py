"""Alert truth: recovered sources must not keep paging Telegram."""
from __future__ import annotations

import pytest

from backend.core.notifications import admin_alerts


def _health(last_status: str, *, fails: int = 6, running: bool = False):
    return {
        "source": "kimdis",
        "last_success": {"completed_at": "2026-10-23T18:00:00+00:00"},
        "last_run": {"status": last_status},
        "failed_runs_24h": fails,
        "running": running,
        "minutes_since_success": 10,
    }


@pytest.mark.asyncio
async def test_recovered_source_is_not_alerted(monkeypatch):
    async def fake_sources():
        return [_health("succeeded")]

    async def fake_background():
        return []

    monkeypatch.setattr(admin_alerts.crawler_run_repo, "source_health", fake_sources)
    monkeypatch.setattr(admin_alerts.crawler_run_repo, "background_health", fake_background)
    assert await admin_alerts._alert_sources() == []


@pytest.mark.asyncio
async def test_current_failure_is_alerted(monkeypatch):
    async def fake_sources():
        return [_health("failed")]

    async def fake_background():
        return []

    monkeypatch.setattr(admin_alerts.crawler_run_repo, "source_health", fake_sources)
    monkeypatch.setattr(admin_alerts.crawler_run_repo, "background_health", fake_background)
    problems = await admin_alerts._alert_sources()
    assert len(problems) == 1
    assert problems[0][0] == "source:kimdis"
    assert "failed" in problems[0][2]
