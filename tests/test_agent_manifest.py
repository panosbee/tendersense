"""Live system manifest and deterministic proactive alerts."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from backend.core.agent import manifest
from backend.core.agent.alerts import build_alerts


def test_manifest_pages_and_tools_are_live():
    pages = manifest.page_manifest()
    assert {p["path"] for p in pages} >= {"/graph", "/capabilities"}
    assert any(p["path"] == "/cases" for p in pages)
    names = {t["name"] for t in manifest.tool_manifest()}
    assert {"kalchas_snapshot", "system_manifest", "unified_graph"} <= names


def test_walk_routes_expands_included_routers():
    route = SimpleNamespace(path="/api/example", methods={"GET"})
    inner = SimpleNamespace(routes=[route])
    wrapper = SimpleNamespace(original_router=inner)
    assert list(manifest._walk_routes([wrapper])) == [route]


def test_feature_manifest_marks_cpv_reports_enterprise():
    features = {f["key"]: f["plans"] for f in manifest.feature_manifest()}
    assert "enterprise" in features["cpv_reports"]
    assert "starter" not in features["cpv_reports"]


def test_changelog_reads_json_and_merges(monkeypatch, tmp_path):
    path = tmp_path / "changelog.json"
    path.write_text(
        '[{"at":"2026-10-26","change":"JSON change","paths":["/cases"]}]',
        encoding="utf-8",
    )
    monkeypatch.setattr(manifest, "CHANGELOG_PATH", path)
    monkeypatch.setattr(manifest, "_git_entries", lambda days=30: [{
        "at": "2026-10-25", "change": "Git change", "paths": [],
        "source": "git",
    }])
    manifest._changelog_cache = (0.0, [])
    rows = manifest.recent_changes(limit=5, refresh=True)
    assert [r["change"] for r in rows] == ["JSON change", "Git change"]


def test_changelog_falls_back_when_sources_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(manifest, "CHANGELOG_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(manifest, "_git_entries", lambda days=30: [])
    manifest._changelog_cache = (0.0, [])
    rows = manifest.recent_changes(limit=3, refresh=True)
    assert rows and rows[0]["source"] == "fallback"


def test_proactive_alerts_are_ranked_and_capped():
    now = datetime(2026, 10, 26, 9, 0, tzinfo=timezone.utc)
    alerts = build_alerts(
        reports=[{"name": "Uni Systems", "counts": {"tenders": 2, "ted": 1}}],
        findings=[{"title": "Board change"}],
        links=[{"hypothesis": "Shared board"}],
        urgent=[{
            "tender_id": "t1", "title": "Tender",
            "deadline": (now + timedelta(hours=10)).isoformat(),
        }],
        digest={"_id": "d1", "items": [{"story": "New fit", "link": "/tenders/t1"}]},
        review_count=2,
        new_findings=1,
        now=now,
    )
    assert len(alerts) <= 6
    assert alerts[0]["kind"] == "deadline"
    assert alerts[0]["severity"] == "critical"
    assert {a["kind"] for a in alerts} >= {
        "deadline", "digest", "finding", "link_review", "reports",
    }
    again = build_alerts(
        reports=[{"name": "Uni Systems", "counts": {"tenders": 3}}],
        urgent=[{
            "tender_id": "t1", "title": "Tender",
            "deadline": (now + timedelta(hours=10)).isoformat(),
        }],
        now=now,
    )
    assert sum(a["kind"] == "deadline" for a in again) == 1
