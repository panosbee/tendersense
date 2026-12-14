"""Static contract for the rank-only Win Intelligence tender tab."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "frontend" / "tender.html").read_text(encoding="utf-8")
JS = (ROOT / "frontend" / "static" / "js" / "tender.js").read_text(encoding="utf-8")
API = (ROOT / "backend" / "api" / "tenders.py").read_text(encoding="utf-8")


def test_win_intel_tab_and_disclaimer():
    assert "Win Intelligence" in HTML
    assert "winintel" in HTML
    assert "Rank-only" in HTML
    assert "personal P(win)" in HTML
    assert "/win-intelligence" in JS
    assert "loadWinIntel" in JS


def test_win_intel_endpoint_is_registered():
    assert "/{tender_id}/win-intelligence" in API
