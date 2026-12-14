"""Static contract: Live Object drawer exposes public exposure for companies."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "frontend" / "static" / "js" / "drawer.js").read_text(encoding="utf-8")
API = (ROOT / "backend" / "api" / "drawer.py").read_text(encoding="utf-8")


def test_drawer_public_exposure_wired():
    assert "PUBLIC EXPOSURE" in JS
    assert "renderPublicExposure" in JS
    assert 'out["public_exposure"]' in API
