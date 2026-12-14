"""Tests για FundSense F7 Project Twins (pure): sectors, readiness, fit,
next actions."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.core.fundsense.projects import (
    derive_sectors,
    evaluate_project_fit,
    next_actions,
    project_public,
    readiness,
)

FULL_PROJECT = {
    "title": "AI platform for cybersecurity in public sector",
    "summary": "Cloud-based threat intelligence με machine learning.",
    "sectors": [],
    "trl": 6,
    "budget_eur": 2_000_000,
    "consortium": [
        {"name": "A", "country": "GR"}, {"name": "B", "country": "DE"},
        {"name": "C", "country": "FR"},
    ],
    "keywords": ["threat intelligence", "cloud", "public sector"],
}


def test_derive_sectors_from_text() -> None:
    sectors = derive_sectors(FULL_PROJECT)
    assert "cybersecurity" in sectors
    assert "cloud" in sectors
    assert "ai" in sectors


def test_readiness_full_vs_empty() -> None:
    full = readiness(FULL_PROJECT)
    assert all(item["done"] for item in full)

    empty = readiness({"title": "X", "consortium": [], "keywords": []})
    assert not all(item["done"] for item in empty)
    assert any(item["key"] == "trl" and not item["done"] for item in empty)


def test_readiness_english_labels() -> None:
    items = readiness({"title": "X", "consortium": [], "keywords": []},
                      lang="en")
    labels = [i["label"] for i in items]
    assert any("Consortium of" in label for label in labels)
    assert any("Technology readiness" in label or "TRL" in label
               for label in labels)


def test_next_actions_english_deadline() -> None:
    matches = [{"title": "AI call", "days_left": 5,
                "fit": {"verdict": "match"}}]
    actions = next_actions({"title": "X", "sectors": ["ai"]}, matches,
                           lang="en")
    assert any("Nearest relevant deadline" in a for a in actions)


def test_readiness_consortium_needs_three_countries() -> None:
    two = dict(FULL_PROJECT)
    two["consortium"] = [{"name": "A", "country": "GR"},
                         {"name": "B", "country": "GR"}]
    items = {i["key"]: i["done"] for i in readiness(two)}
    assert items["consortium"] is False


def test_evaluate_project_fit() -> None:
    match = evaluate_project_fit(
        FULL_PROJECT, {"title": "AI for threat detection in networks"})
    assert match["verdict"] == "match"
    assert "ai" in match["matched_sectors"]

    unknown = evaluate_project_fit(
        FULL_PROJECT, {"title": "Rail transport infrastructure"})
    assert unknown["verdict"] == "unknown"

    mismatch = evaluate_project_fit(
        {"title": "X", "sectors": ["telecommunications"], "keywords": []},
        {"title": "Hospital electronic health records platform"})
    assert mismatch["verdict"] in ("mismatch", "unknown")


def test_evaluate_project_fit_research_fields() -> None:
    project = {"title": "X", "sectors": [],
               "research_fields": ["public health", "epidemiology"]}
    match = evaluate_project_fit(
        project, {"title": "Public health emergency preparedness and "
                           "epidemiology systems"})
    assert match["verdict"] == "match"
    assert "public health" in match["matched_fields"]

    weak = evaluate_project_fit(project, {"title": "Public health in cities"})
    assert weak["verdict"] == "unknown"  # 1 hit → abstention


def test_next_actions_includes_missing_and_deadline() -> None:
    project = {"title": "X", "sectors": ["ai"], "consortium": [],
               "keywords": []}
    matches = [
        {"title": "AI call", "days_left": 7,
         "fit": {"verdict": "match"}},
        {"title": "Άσχετο", "days_left": 2,
         "fit": {"verdict": "mismatch"}},
    ]
    actions = next_actions(project, matches)
    assert any("TRL" in a for a in actions)
    assert any("Πλησιέστερη σχετική προθεσμία" in a and "7" in a
               for a in actions)


def test_project_public_shape() -> None:
    doc = {**FULL_PROJECT, "_id": "abc",
           "updated_at": datetime(2026, 10, 2, tzinfo=timezone.utc)}
    out = project_public(doc)
    assert out["id"] == "abc"
    assert out["readiness"]
    assert "cybersecurity" in out["sectors"]
