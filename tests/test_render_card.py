"""Tests: render_card spec (pure — validation + caps!)."""
from __future__ import annotations

from backend.core.agent.tools import render_card_spec


def test_card_basic() -> None:
    c = render_card_spec(title="SPACE HELLAS", subtitle="ΑΦΜ 094149709",
                         badge_label="Risk: Σταθερή", badge_tone="green",
                         metrics=[{"label": "P(δυσχέρεια)", "value": "8%"}],
                         bullets=["network", "maintenance"],
                         footer="πηγή: ΔΙΑΥΓΕΙΑ")
    assert c["render"] == "card"
    assert c["badge"]["tone"] == "green"
    assert c["metrics"][0]["value"] == "8%"


def test_card_caps_and_tone() -> None:
    c = render_card_spec(title="T" * 200, badge_label="X",
                         badge_tone="purple",
                         metrics=[{"label": "x", "value": "1"}] * 20,
                         bullets=["b"] * 30)
    assert len(c["title"]) <= 90
    assert c["badge"]["tone"] == "slate"
    assert len(c["metrics"]) <= 6
    assert len(c["bullets"]) <= 8


def test_card_dirty_metrics_filtered() -> None:
    c = render_card_spec(title="X", metrics=[
        {"label": "ok", "value": "1"}, {"label": "", "value": "2"},
        "not-a-dict", {"label": "no-value", "value": ""}])
    assert len(c["metrics"]) == 1
