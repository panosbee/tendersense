"""Static contract for InvestSense public-exposure surface."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "frontend" / "investsense.html").read_text(encoding="utf-8")
API = (ROOT / "backend" / "api" / "investsense.py").read_text(encoding="utf-8")


def test_public_exposure_card_and_endpoint():
    assert "Public exposure" in HTML
    assert "publicExposure" in HTML
    assert "/public-exposure" in API
