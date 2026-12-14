"""Static contracts for unified graph evidence in customer modules."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_opportunities_show_graph_evidence():
    html = _read("frontend/opportunities.html")
    assert "graph_evidence" in html
    assert "συμβάσεις φορέα" in html


def test_radar_renders_signal_project_paths():
    js = _read("frontend/static/js/radar.js")
    assert "graph_paths" in js
    assert "SIGNAL_LINKED_TO_PROJECT" not in js
    assert "Graph:" in js


def test_risk_renders_ownership_or_contract_path():
    html = _read("frontend/investsense.html")
    assert "firstRiskPath" in html
    assert "Ownership:" in html
    assert "Contract:" in html


def test_intel_dark_room_renders_graph_paths():
    js = _read("frontend/static/js/darkroom.js")
    assert "graph_paths" in js
    assert "Graph:" in js
