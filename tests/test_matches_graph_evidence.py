"""Static contract for unified graph evidence in match detail."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "frontend" / "matches.html").read_text(encoding="utf-8")
JS = (ROOT / "frontend" / "static" / "js" / "matches.js").read_text(encoding="utf-8")


def test_match_detail_renders_unified_graph_evidence():
    assert "Unified Graph Evidence" in HTML
    assert "tsShowGraphEvidence" in HTML
    assert "graph-evidence-modal" in HTML
    assert "graph-evidence-modal-body" in HTML


def test_matches_js_exposes_graph_evidence():
    assert "graphEvidenceFor(match)" in JS
    assert "graph_evidence" in JS
