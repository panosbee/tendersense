"""Risk workspace must fall back to public-exposure diagnostic heatmap."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "frontend" / "investsense.html").read_text(encoding="utf-8")
JS = (ROOT / "backend" / "core" / "investsense" / "risk_ledger.py").read_text(encoding="utf-8")


def test_risk_public_heatmap_fallback():
    assert "buildPublicRiskHeatmap" in HTML
    assert "riskHeatmapNote" in HTML
    assert "public_exposure" in JS
    assert "public_exposure" in HTML
    assert "display:contents" in HTML
    assert "importPublicExposures" in HTML
    assert "/risk/exposures/import-public" in HTML
